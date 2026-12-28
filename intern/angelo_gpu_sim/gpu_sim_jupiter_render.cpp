/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * Angelo v4.0.0 Native C++17 Multi-Core + Metal/CUDA Render Silicon:
 *  - JUPITER-01 PHOTON-ADJOINT: Reverse-mode differentiable PBR + O(1)-memory path-replay & Adam
 *  - JUPITER-02 NEURAL-RADIANCE-CACHE: Multiresolution Instant-NGP hash-grid + MLP & ReSTIR reuse
 *  - JUPITER-03 GAUSSIAN-HYBRID-PROXY: Relightable 2D/3D surfels, hierarchical LOD, tile splat & SDF
 */

#define ANGELO_JUPITER_RENDER_INTERNAL
#include "angelo_jupiter_render_api.h"
#include "gpu_sim_parallel.hh"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <limits>
#include <memory>
#include <mutex>
#include <unordered_map>
#include <vector>

namespace {

static_assert(sizeof(AngeloJupiterSurfel) == 64, "AngeloJupiterSurfel ABI layout mismatch");

constexpr float kPi = 3.14159265358979323846f;
constexpr float kInvPi = 0.31830988618379067154f;

static inline float clampf(float v, float lo, float hi)
{
  return v < lo ? lo : (v > hi ? hi : v);
}

static inline float clamp01(float v)
{
  return v < 0.0f ? 0.0f : (v > 1.0f ? 1.0f : v);
}

static inline void norm3(const float in[3], float out[3])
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

static inline void build_onb(const float N[3], float T[3], float B[3])
{
  const float sign = (N[2] >= 0.0f) ? 1.0f : -1.0f;
  const float a = -1.0f / (sign + N[2]);
  const float b = N[0] * N[1] * a;
  T[0] = 1.0f + sign * N[0] * N[0] * a;
  T[1] = sign * b;
  T[2] = -sign * N[0];
  B[0] = b;
  B[1] = sign + N[1] * N[1] * a;
  B[2] = -N[1];
}

/* Deterministic Philox-4x32-10 counter-based PRNG (O(1) state, identical across OS/CPU/GPU). */
static inline void philox4x32_10(uint32_t c0,
                                 uint32_t c1,
                                 uint32_t c2,
                                 uint32_t c3,
                                 uint32_t k0,
                                 uint32_t k1,
                                 uint32_t out[4])
{
  constexpr uint32_t kMul0 = 0xD2511F53u;
  constexpr uint32_t kMul1 = 0xCD9E8D57u;
  constexpr uint32_t kWeyl0 = 0x9E3779B9u;
  constexpr uint32_t kWeyl1 = 0xBB67AE85u;
  for (int r = 0; r < 10; ++r) {
    const uint64_t p0 = uint64_t(kMul0) * uint64_t(c0);
    const uint64_t p1 = uint64_t(kMul1) * uint64_t(c2);
    const uint32_t hi0 = uint32_t(p0 >> 32u);
    const uint32_t lo0 = uint32_t(p0 & 0xFFFFFFFFu);
    const uint32_t hi1 = uint32_t(p1 >> 32u);
    const uint32_t lo1 = uint32_t(p1 & 0xFFFFFFFFu);
    const uint32_t nc0 = hi1 ^ c1 ^ k0;
    const uint32_t nc1 = lo1;
    const uint32_t nc2 = hi0 ^ c3 ^ k1;
    const uint32_t nc3 = lo0;
    c0 = nc0;
    c1 = nc1;
    c2 = nc2;
    c3 = nc3;
    k0 += kWeyl0;
    k1 += kWeyl1;
  }
  out[0] = c0;
  out[1] = c1;
  out[2] = c2;
  out[3] = c3;
}

static inline float u32_to_unit_float(uint32_t x)
{
  return float(x >> 8u) * (1.0f / 16777216.0f);
}

static inline bool checked_mul_size(size_t a, size_t b, size_t &out)
{
  if (a == 0u || b == 0u) {
    out = 0u;
    return true;
  }
  if (a > std::numeric_limits<size_t>::max() / b) {
    return false;
  }
  out = a * b;
  return true;
}

static inline float softplus(float z)
{
  if (z > 20.0f) {
    return z;
  }
  return std::max(z, 0.0f) + std::log1p(std::exp(-std::fabs(z)));
}

static inline float sigmoid(float z)
{
  if (z >= 0.0f) {
    const float ez = std::exp(-z);
    return 1.0f / (1.0f + ez);
  }
  const float ez = std::exp(z);
  return ez / (1.0f + ez);
}

/* ==================== JUPITER-01: PHOTON-ADJOINT PBR + PATH-REPLAY ==================== */

struct AdjointPrepared {
  float alb[3];
  float r;
  float dr_dp3;
  float met;
  float d_len2;
  float inv_d_len;
  float L[3];
  float lrgb[3];
  float env[3];
  float exposure;
  float spec_ior;
  float f0_diel;
  float F0[3];
  float alpha;
  float alpha2;
  float k_ggx;
  float spec_env_w;
};

static inline AdjointPrepared prepare_adjoint_params(const float params[16])
{
  AdjointPrepared A{};
  A.alb[0] = params[0];
  A.alb[1] = params[1];
  A.alb[2] = params[2];
  const float raw_r = params[3];
  A.r = clampf(raw_r, 0.02f, 1.0f);
  A.dr_dp3 = (raw_r > 0.02f && raw_r < 1.0f) ? 1.0f : 0.0f;
  A.met = params[4];
  const float dx = params[5], dy = params[6], dz = params[7];
  A.d_len2 = dx * dx + dy * dy + dz * dz;
  if (A.d_len2 > 1e-12f) {
    A.inv_d_len = 1.0f / std::sqrt(A.d_len2);
    A.L[0] = dx * A.inv_d_len;
    A.L[1] = dy * A.inv_d_len;
    A.L[2] = dz * A.inv_d_len;
  }
  else {
    A.inv_d_len = 0.0f;
    A.L[0] = 0.0f;
    A.L[1] = 0.0f;
    A.L[2] = 1.0f;
  }
  A.lrgb[0] = params[8];
  A.lrgb[1] = params[9];
  A.lrgb[2] = params[10];
  A.env[0] = params[11];
  A.env[1] = params[12];
  A.env[2] = params[13];
  A.exposure = params[14];
  A.spec_ior = params[15];
  A.f0_diel = 0.08f * A.spec_ior;
  for (int c = 0; c < 3; ++c) {
    A.F0[c] = A.f0_diel * (1.0f - A.met) + A.alb[c] * A.met;
  }
  A.alpha = A.r * A.r;
  A.alpha2 = A.alpha * A.alpha;
  A.k_ggx = 0.125f * (A.r + 1.0f) * (A.r + 1.0f);
  A.spec_env_w = 1.0f - 0.7f * A.r;
  return A;
}

/* Evaluate direct Cook-Torrance GGX + Lambert radiance for unit L_dir (forward only). */
static inline void eval_direct_forward(const AdjointPrepared &A,
                                       const float N[3],
                                       const float V[3],
                                       float NdotV,
                                       const float L_dir[3],
                                       float out_direct[3])
{
  const float NdotL = N[0] * L_dir[0] + N[1] * L_dir[1] + N[2] * L_dir[2];
  if (NdotL <= 0.0f) {
    out_direct[0] = 0.0f;
    out_direct[1] = 0.0f;
    out_direct[2] = 0.0f;
    return;
  }
  const float hrx = V[0] + L_dir[0];
  const float hry = V[1] + L_dir[1];
  const float hrz = V[2] + L_dir[2];
  const float h_len2 = hrx * hrx + hry * hry + hrz * hrz;
  float H[3] = {N[0], N[1], N[2]};
  if (h_len2 > 1e-10f) {
    const float h_inv = 1.0f / std::sqrt(h_len2);
    H[0] = hrx * h_inv;
    H[1] = hry * h_inv;
    H[2] = hrz * h_inv;
  }
  const float NdotH = std::max(N[0] * H[0] + N[1] * H[1] + N[2] * H[2], 0.0f);
  const float VdotH = clamp01(V[0] * H[0] + V[1] * H[1] + V[2] * H[2]);

  const float denom_d = NdotH * NdotH * (A.alpha2 - 1.0f) + 1.0f;
  const float D = A.alpha2 / (kPi * denom_d * denom_d);
  const float G_V = NdotV / (NdotV * (1.0f - A.k_ggx) + A.k_ggx);
  const float G_L = NdotL / (NdotL * (1.0f - A.k_ggx) + A.k_ggx);
  const float spec_scalar = (D * G_V * G_L) / (4.0f * NdotV);

  const float omv = 1.0f - VdotH;
  const float omv2 = omv * omv;
  const float omv5 = omv2 * omv2 * omv;
  const float nl_pi = NdotL * kInvPi;

  for (int c = 0; c < 3; ++c) {
    const float F = A.F0[c] + (1.0f - A.F0[c]) * omv5;
    const float spec = spec_scalar * F;
    const float diff = (1.0f - F) * (1.0f - A.met) * A.alb[c] * nl_pi;
    out_direct[c] = (diff + spec) * A.lrgb[c];
  }
}

/* Exact reverse-mode adjoint of direct Cook-Torrance GGX + Lambert wrt (alb, r, met, F0, lrgb, L_dir). */
static inline void eval_direct_backward(const AdjointPrepared &A,
                                        const float N[3],
                                        const float V[3],
                                        float NdotV,
                                        const float L_dir[3],
                                        const float drad[3],
                                        float d_alb[3],
                                        float &d_r,
                                        float &d_met,
                                        float d_F0[3],
                                        float d_lrgb[3],
                                        float d_Ldir[3])
{
  const float raw_NdotL = N[0] * L_dir[0] + N[1] * L_dir[1] + N[2] * L_dir[2];
  if (raw_NdotL <= 0.0f) {
    return;
  }
  const float NdotL = raw_NdotL;
  const float hrx = V[0] + L_dir[0];
  const float hry = V[1] + L_dir[1];
  const float hrz = V[2] + L_dir[2];
  const float h_len2 = hrx * hrx + hry * hry + hrz * hrz;
  float h_inv = 0.0f;
  float H[3] = {N[0], N[1], N[2]};
  if (h_len2 > 1e-10f) {
    h_inv = 1.0f / std::sqrt(h_len2);
    H[0] = hrx * h_inv;
    H[1] = hry * h_inv;
    H[2] = hrz * h_inv;
  }
  const float raw_NdotH = N[0] * H[0] + N[1] * H[1] + N[2] * H[2];
  const float NdotH = std::max(raw_NdotH, 0.0f);
  const float raw_VdotH = V[0] * H[0] + V[1] * H[1] + V[2] * H[2];
  const float VdotH = clamp01(raw_VdotH);

  const float denom_d = NdotH * NdotH * (A.alpha2 - 1.0f) + 1.0f;
  const float D = A.alpha2 / (kPi * denom_d * denom_d);
  const float denom_gv = NdotV * (1.0f - A.k_ggx) + A.k_ggx;
  const float G_V = NdotV / denom_gv;
  const float denom_gl = NdotL * (1.0f - A.k_ggx) + A.k_ggx;
  const float G_L = NdotL / denom_gl;
  const float spec_scalar = (D * G_V * G_L) / (4.0f * NdotV);

  const float omv = 1.0f - VdotH;
  const float omv2 = omv * omv;
  const float omv4 = omv2 * omv2;
  const float omv5 = omv4 * omv;
  const float nl_pi = NdotL * kInvPi;

  float d_NdotL = 0.0f;
  float d_spec_scalar = 0.0f;
  float d_omv5 = 0.0f;

  for (int c = 0; c < 3; ++c) {
    const float F = A.F0[c] + (1.0f - A.F0[c]) * omv5;
    const float spec = spec_scalar * F;
    const float diff = (1.0f - F) * (1.0f - A.met) * A.alb[c] * nl_pi;
    d_lrgb[c] += drad[c] * (diff + spec);

    const float db = drad[c] * A.lrgb[c];
    const float d_F = db * (spec_scalar - (1.0f - A.met) * A.alb[c] * nl_pi);
    d_met -= db * (1.0f - F) * A.alb[c] * nl_pi;
    d_alb[c] += db * (1.0f - F) * (1.0f - A.met) * nl_pi;
    d_NdotL += db * (1.0f - F) * (1.0f - A.met) * A.alb[c] * kInvPi;
    d_spec_scalar += db * F;
    d_F0[c] += d_F * (1.0f - omv5);
    d_omv5 += d_F * (1.0f - A.F0[c]);
  }

  const float d_VdotH = (raw_VdotH > 0.0f && raw_VdotH < 1.0f) ? (-5.0f * omv4 * d_omv5) : 0.0f;
  const float inv_4nv = 1.0f / (4.0f * NdotV);
  const float d_D = d_spec_scalar * (G_V * G_L) * inv_4nv;
  const float d_GV = d_spec_scalar * (D * G_L) * inv_4nv;
  const float d_GL = d_spec_scalar * (D * G_V) * inv_4nv;

  float d_alpha2 = d_D / (kPi * denom_d * denom_d);
  const float d_denom_d = -2.0f * d_D * D / denom_d;
  d_alpha2 += d_denom_d * NdotH * NdotH;
  const float d_NdotH = d_denom_d * 2.0f * NdotH * (A.alpha2 - 1.0f);
  d_r += d_alpha2 * 4.0f * A.r * A.r * A.r;

  float d_k = d_GV * (NdotV * (NdotV - 1.0f)) / (denom_gv * denom_gv);
  d_NdotL += d_GL * A.k_ggx / (denom_gl * denom_gl);
  d_k += d_GL * (NdotL * (NdotL - 1.0f)) / (denom_gl * denom_gl);
  d_r += d_k * 0.25f * (A.r + 1.0f);

  const float nh_g = (raw_NdotH > 0.0f) ? d_NdotH : 0.0f;
  const float dH[3] = {
      nh_g * N[0] + d_VdotH * V[0],
      nh_g * N[1] + d_VdotH * V[1],
      nh_g * N[2] + d_VdotH * V[2],
  };
  if (h_len2 > 1e-10f) {
    const float dH_dot_H = dH[0] * H[0] + dH[1] * H[1] + dH[2] * H[2];
    for (int a = 0; a < 3; ++a) {
      d_Ldir[a] += h_inv * (dH[a] - dH_dot_H * H[a]);
    }
  }
  for (int a = 0; a < 3; ++a) {
    d_Ldir[a] += d_NdotL * N[a];
  }
}

static inline void sample_path_replay_dirs(uint32_t pixel_idx,
                                           uint32_t sample_idx,
                                           uint32_t seed,
                                           const float N[3],
                                           const float T[3],
                                           const float B[3],
                                           const float L[3],
                                           float out_Ls[3],
                                           float &out_Lraw_inv,
                                           float out_Bs[3])
{
  uint32_t rnd[4];
  philox4x32_10(pixel_idx, sample_idx, 0xA1B2C3D4u, 0u, seed, seed ^ 0x55AA33CCu, rnd);
  const float u0 = u32_to_unit_float(rnd[0]);
  const float u1 = u32_to_unit_float(rnd[1]);
  const float u2 = u32_to_unit_float(rnd[2]);
  const float u3 = u32_to_unit_float(rnd[3]);

  /* Deterministic 3D light-disk jitter (independent of L for exact normalization Jacobian). */
  const float phi_j = 2.0f * kPi * u0;
  const float z_j = 2.0f * u1 - 1.0f;
  const float r_j = std::sqrt(std::max(0.0f, 1.0f - z_j * z_j));
  const float lrx = L[0] + 0.025f * r_j * std::cos(phi_j);
  const float lry = L[1] + 0.025f * r_j * std::sin(phi_j);
  const float lrz = L[2] + 0.025f * z_j;
  const float lr_len2 = lrx * lrx + lry * lry + lrz * lrz;
  if (lr_len2 > 1e-12f) {
    out_Lraw_inv = 1.0f / std::sqrt(lr_len2);
    out_Ls[0] = lrx * out_Lraw_inv;
    out_Ls[1] = lry * out_Lraw_inv;
    out_Ls[2] = lrz * out_Lraw_inv;
  }
  else {
    out_Lraw_inv = 0.0f;
    out_Ls[0] = L[0];
    out_Ls[1] = L[1];
    out_Ls[2] = L[2];
  }

  /* Cosine-weighted hemisphere bounce direction around N (constant wrt params). */
  const float phi_b = 2.0f * kPi * u2;
  const float rad_b = std::sqrt(u3);
  const float z_b = std::sqrt(std::max(0.0f, 1.0f - u3));
  const float cx = rad_b * std::cos(phi_b);
  const float cy = rad_b * std::sin(phi_b);
  out_Bs[0] = cx * T[0] + cy * B[0] + z_b * N[0];
  out_Bs[1] = cx * T[1] + cy * B[1] + z_b * N[1];
  out_Bs[2] = cx * T[2] + cy * B[2] + z_b * N[2];
}

static int32_t cpu_photon_adjoint_eval(const float *gbuf_pos_xyz,
                                       const float *gbuf_nrm_xyz,
                                       const float *gbuf_view_xyz,
                                       const float *gbuf_mask,
                                       const float *target_rgb,
                                       int32_t num_pixels,
                                       const float params[16],
                                       int32_t spp,
                                       uint32_t seed,
                                       float *out_rendered_rgb,
                                       float *out_loss,
                                       float out_grads[16])
{
  (void)gbuf_pos_xyz;
  const AdjointPrepared A = prepare_adjoint_params(params);
  const int32_t eff_spp = std::max<int32_t>(1, spp);
  const float inv_spp = 1.0f / float(eff_spp);
  const bool need_loss = (target_rgb != nullptr);
  const bool need_grad = (target_rgb != nullptr && out_grads != nullptr);

  struct ChunkAccum {
    double loss_sum = 0.0;
    int64_t active_count = 0;
    double grad[16] = {};
  };

  constexpr int32_t kGrain = 512;
  const int32_t num_chunks = 1 + (num_pixels - 1) / kGrain;
  std::vector<ChunkAccum> chunks(static_cast<size_t>(num_chunks));

  angelo_gpu_sim::parallel_for(
      num_chunks,
      [&](int32_t c_beg, int32_t c_end) {
        for (int32_t ci = c_beg; ci < c_end; ++ci) {
          const int32_t p_beg = ci * kGrain;
          const int32_t p_end = p_beg + std::min<int32_t>(kGrain, num_pixels - p_beg);
          ChunkAccum &acc = chunks[size_t(ci)];

          for (int32_t i = p_beg; i < p_end; ++i) {
            const size_t b3 = size_t(i) * 3u;
            const float mask_v = gbuf_mask ? gbuf_mask[i] : 1.0f;
            if (mask_v <= 0.0f) {
              if (out_rendered_rgb) {
                out_rendered_rgb[b3 + 0u] = 0.0f;
                out_rendered_rgb[b3 + 1u] = 0.0f;
                out_rendered_rgb[b3 + 2u] = 0.0f;
              }
              continue;
            }

            float N[3], V[3];
            norm3(gbuf_nrm_xyz + b3, N);
            norm3(gbuf_view_xyz + b3, V);
            const float NdotV = std::max(N[0] * V[0] + N[1] * V[1] + N[2] * V[2], 1e-4f);
            const float hemi = 0.5f + 0.5f * N[2];
            const float omnv = 1.0f - NdotV;
            const float omnv2 = omnv * omnv;
            const float omnv5 = omnv2 * omnv2 * omnv;

            float f_env[3], env_spec[3], env_diff[3];
            for (int c = 0; c < 3; ++c) {
              env_diff[c] = (1.0f - A.met) * A.alb[c] * hemi;
              f_env[c] = A.F0[c] + (1.0f - A.F0[c]) * omnv5;
              env_spec[c] = f_env[c] * A.spec_env_w * hemi;
            }

            float rad[3] = {0.0f, 0.0f, 0.0f};
            float T_onb[3] = {1.0f, 0.0f, 0.0f};
            float B_onb[3] = {0.0f, 1.0f, 0.0f};
            if (eff_spp == 1) {
              float direct[3];
              eval_direct_forward(A, N, V, NdotV, A.L, direct);
              for (int c = 0; c < 3; ++c) {
                rad[c] = direct[c] + (env_diff[c] + env_spec[c]) * A.env[c];
              }
            }
            else {
              build_onb(N, T_onb, B_onb);
              for (int32_t s = 0; s < eff_spp; ++s) {
                float Ls[3], Bs[3];
                float Lraw_inv = 0.0f;
                sample_path_replay_dirs(
                    uint32_t(i), uint32_t(s), seed, N, T_onb, B_onb, A.L, Ls, Lraw_inv, Bs);
                float direct_s[3];
                eval_direct_forward(A, N, V, NdotV, Ls, direct_s);
                const float b_hemi = 0.5f + 0.5f * Bs[2];
                const float b_dot_L = Bs[0] * A.L[0] + Bs[1] * A.L[1] + Bs[2] * A.L[2];
                const float b_align = (b_dot_L > 0.0f) ? b_dot_L : 0.0f;
                for (int c = 0; c < 3; ++c) {
                  const float ind_diff =
                      (1.0f - A.met) * A.alb[c] * (A.env[c] * b_hemi + 0.15f * b_align * A.lrgb[c]);
                  rad[c] += direct_s[c] + env_spec[c] * A.env[c] + ind_diff;
                }
              }
              for (int c = 0; c < 3; ++c) {
                rad[c] *= inv_spp;
              }
            }

            const float out0 = A.exposure * rad[0];
            const float out1 = A.exposure * rad[1];
            const float out2 = A.exposure * rad[2];
            /* Read target before writing out_rendered_rgb to remain safe if buffers alias. */
            const float t0 = need_loss ? target_rgb[b3 + 0u] : 0.0f;
            const float t1 = need_loss ? target_rgb[b3 + 1u] : 0.0f;
            const float t2 = need_loss ? target_rgb[b3 + 2u] : 0.0f;
            if (out_rendered_rgb) {
              out_rendered_rgb[b3 + 0u] = out0;
              out_rendered_rgb[b3 + 1u] = out1;
              out_rendered_rgb[b3 + 2u] = out2;
            }

            if (!need_loss) {
              continue;
            }

            const float e0 = out0 - t0;
            const float e1 = out1 - t1;
            const float e2 = out2 - t2;
            acc.loss_sum += double(e0) * double(e0) + double(e1) * double(e1) + double(e2) * double(e2);
            acc.active_count += 1;

            if (!need_grad) {
              continue;
            }

            const float drgb[3] = {2.0f * e0, 2.0f * e1, 2.0f * e2};
            acc.grad[14] += double(drgb[0]) * double(rad[0]) + double(drgb[1]) * double(rad[1]) +
                            double(drgb[2]) * double(rad[2]);

            const float drad[3] = {
                drgb[0] * A.exposure,
                drgb[1] * A.exposure,
                drgb[2] * A.exposure,
            };

            float d_alb[3] = {0.0f, 0.0f, 0.0f};
            float d_r = 0.0f;
            float d_met = 0.0f;
            float d_F0[3] = {0.0f, 0.0f, 0.0f};
            float d_lrgb[3] = {0.0f, 0.0f, 0.0f};
            float d_env[3] = {0.0f, 0.0f, 0.0f};
            float d_L[3] = {0.0f, 0.0f, 0.0f};

            /* Env specular backprop (common to spp == 1 and spp > 1). */
            const float env_f_scale = A.spec_env_w * hemi * (1.0f - omnv5);
            for (int c = 0; c < 3; ++c) {
              d_env[c] += drad[c] * env_spec[c];
              const float det = drad[c] * A.env[c];
              d_r -= 0.7f * det * f_env[c] * hemi;
              d_F0[c] += det * env_f_scale;
            }

            if (eff_spp == 1) {
              /* Analytic env diffuse backprop. */
              for (int c = 0; c < 3; ++c) {
                d_env[c] += drad[c] * env_diff[c];
                const float det = drad[c] * A.env[c];
                d_alb[c] += det * (1.0f - A.met) * hemi;
                d_met -= det * A.alb[c] * hemi;
              }
              eval_direct_backward(A, N, V, NdotV, A.L, drad, d_alb, d_r, d_met, d_F0, d_lrgb, d_L);
            }
            else {
              /* O(1)-memory Path Replay Backpropagation across all samples s = 0..spp-1. */
              const float drad_s[3] = {drad[0] * inv_spp, drad[1] * inv_spp, drad[2] * inv_spp};
              for (int32_t s = 0; s < eff_spp; ++s) {
                float Ls[3], Bs[3];
                float Lraw_inv = 0.0f;
                sample_path_replay_dirs(
                    uint32_t(i), uint32_t(s), seed, N, T_onb, B_onb, A.L, Ls, Lraw_inv, Bs);

                float d_Ls[3] = {0.0f, 0.0f, 0.0f};
                eval_direct_backward(
                    A, N, V, NdotV, Ls, drad_s, d_alb, d_r, d_met, d_F0, d_lrgb, d_Ls);
                if (Lraw_inv > 0.0f) {
                  const float dLs_dot_Ls = d_Ls[0] * Ls[0] + d_Ls[1] * Ls[1] + d_Ls[2] * Ls[2];
                  for (int a = 0; a < 3; ++a) {
                    d_L[a] += Lraw_inv * (d_Ls[a] - dLs_dot_Ls * Ls[a]);
                  }
                }

                /* Indirect 1-bounce GI backprop. */
                const float b_hemi = 0.5f + 0.5f * Bs[2];
                const float b_dot_L = Bs[0] * A.L[0] + Bs[1] * A.L[1] + Bs[2] * A.L[2];
                const float b_align = (b_dot_L > 0.0f) ? b_dot_L : 0.0f;
                float d_b_align = 0.0f;
                for (int c = 0; c < 3; ++c) {
                  const float bounce_light = A.env[c] * b_hemi + 0.15f * b_align * A.lrgb[c];
                  d_alb[c] += drad_s[c] * (1.0f - A.met) * bounce_light;
                  d_met -= drad_s[c] * A.alb[c] * bounce_light;
                  const float d_bl = drad_s[c] * (1.0f - A.met) * A.alb[c];
                  d_env[c] += d_bl * b_hemi;
                  d_lrgb[c] += d_bl * 0.15f * b_align;
                  d_b_align += d_bl * 0.15f * A.lrgb[c];
                }
                if (b_dot_L > 0.0f) {
                  for (int a = 0; a < 3; ++a) {
                    d_L[a] += d_b_align * Bs[a];
                  }
                }
              }
            }

            /* F0 backprop. */
            float d_f0_diel = 0.0f;
            for (int c = 0; c < 3; ++c) {
              d_f0_diel += d_F0[c] * (1.0f - A.met);
              d_met += d_F0[c] * (A.alb[c] - A.f0_diel);
              d_alb[c] += d_F0[c] * A.met;
            }

            acc.grad[0] += double(d_alb[0]);
            acc.grad[1] += double(d_alb[1]);
            acc.grad[2] += double(d_alb[2]);
            acc.grad[3] += double(d_r * A.dr_dp3);
            acc.grad[4] += double(d_met);
            acc.grad[8] += double(d_lrgb[0]);
            acc.grad[9] += double(d_lrgb[1]);
            acc.grad[10] += double(d_lrgb[2]);
            acc.grad[11] += double(d_env[0]);
            acc.grad[12] += double(d_env[1]);
            acc.grad[13] += double(d_env[2]);
            acc.grad[15] += double(0.08f * d_f0_diel);

            /* Unit-vector normalization Jacobian L = d / ||d||. */
            if (A.d_len2 > 1e-12f) {
              const float dL_dot_L = d_L[0] * A.L[0] + d_L[1] * A.L[1] + d_L[2] * A.L[2];
              acc.grad[5] += double(A.inv_d_len * (d_L[0] - dL_dot_L * A.L[0]));
              acc.grad[6] += double(A.inv_d_len * (d_L[1] - dL_dot_L * A.L[1]));
              acc.grad[7] += double(A.inv_d_len * (d_L[2] - dL_dot_L * A.L[2]));
            }
          }
        }
      },
      1);

  if (need_loss) {
    double total_loss = 0.0;
    int64_t total_active = 0;
    double total_grad[16] = {};
    for (const auto &c : chunks) {
      total_loss += c.loss_sum;
      total_active += c.active_count;
      if (need_grad) {
        for (int k = 0; k < 16; ++k) {
          total_grad[k] += c.grad[k];
        }
      }
    }
    if (total_active > 0) {
      const double inv_3n = 1.0 / (3.0 * double(total_active));
      if (out_loss) {
        *out_loss = float(total_loss * inv_3n);
      }
      if (out_grads) {
        for (int k = 0; k < 16; ++k) {
          out_grads[k] = float(total_grad[k] * inv_3n);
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
  else {
    if (out_loss) {
      *out_loss = 0.0f;
    }
    if (out_grads) {
      std::memset(out_grads, 0, 16u * sizeof(float));
    }
  }

  return ANGELO_GPUSIM_BACKEND_CPU;
}

static inline void clamp_adjoint_params(float p[16], const int32_t optimize_mask[16])
{
  auto opt = [&](int idx) -> bool { return (!optimize_mask || optimize_mask[idx] != 0); };
  for (int c = 0; c < 3; ++c) {
    if (opt(c)) {
      p[c] = clampf(p[c], 0.01f, 0.99f);
    }
  }
  if (opt(3)) {
    p[3] = clampf(p[3], 0.04f, 0.99f);
  }
  if (opt(4)) {
    p[4] = clampf(p[4], 0.0f, 1.0f);
  }
  if (opt(5) && opt(6) && opt(7)) {
    const float len2 = p[5] * p[5] + p[6] * p[6] + p[7] * p[7];
    if (len2 > 1e-12f) {
      const float inv = 1.0f / std::sqrt(len2);
      p[5] *= inv;
      p[6] *= inv;
      p[7] *= inv;
    }
    else {
      p[5] = 0.0f;
      p[6] = 0.0f;
      p[7] = 1.0f;
    }
  }
  for (int c = 8; c <= 13; ++c) {
    if (opt(c)) {
      p[c] = clampf(p[c], 0.0f, 1e4f);
    }
  }
  if (opt(14)) {
    p[14] = clampf(p[14], 0.05f, 20.0f);
  }
  if (opt(15)) {
    p[15] = clampf(p[15], 0.0f, 1.0f);
  }
}

/* ==================== JUPITER-02: NEURAL RADIANCE CACHE (INSTANT-NGP) ==================== */

struct NrcInstance {
  std::mutex mtx;
  float bmin[3] = {0.0f, 0.0f, 0.0f};
  float inv_extent[3] = {1.0f, 1.0f, 1.0f};
  int32_t num_levels = 4;
  int32_t hashmap_size = 4096;
  int32_t hidden_dim = 32;
  int32_t in_dim = 14;
  int32_t level_res[8] = {4, 12, 40, 128, 4, 4, 4, 4};

  /* Multiresolution hash table: [num_levels * hashmap_size * 2] */
  std::vector<float> hash_table;
  std::vector<float> hash_m;
  std::vector<float> hash_v;
  std::vector<float> hash_grad;
  std::vector<uint32_t> hash_stamp;
  std::vector<uint32_t> hash_step;
  std::vector<int32_t> touched_entries;
  uint32_t cur_stamp = 0;

  /* 2-hidden-layer MLP weights & biases + Adam moments */
  std::vector<float> w0, b0, w1, b1, w2, b2;
  std::vector<float> m_w0, v_w0, m_b0, v_b0;
  std::vector<float> m_w1, v_w1, m_b1, v_b1;
  std::vector<float> m_w2, v_w2, m_b2, v_b2;
  uint64_t mlp_step = 0;

  void init_weights(uint32_t seed)
  {
    const size_t total_entries = size_t(num_levels) * size_t(hashmap_size);
    hash_table.resize(total_entries * 2u);
    hash_m.assign(total_entries * 2u, 0.0f);
    hash_v.assign(total_entries * 2u, 0.0f);
    hash_grad.assign(total_entries * 2u, 0.0f);
    hash_stamp.assign(total_entries, 0u);
    hash_step.assign(total_entries, 0u);
    touched_entries.clear();
    touched_entries.reserve(total_entries);
    cur_stamp = 0u;
    mlp_step = 0u;

    for (size_t i = 0; i < total_entries; ++i) {
      uint32_t r[4];
      philox4x32_10(uint32_t(i), 0x101u, 0u, 0u, seed, seed ^ 0x9E3779B9u, r);
      hash_table[i * 2u + 0u] = (2.0f * u32_to_unit_float(r[0]) - 1.0f) * 1e-4f;
      hash_table[i * 2u + 1u] = (2.0f * u32_to_unit_float(r[1]) - 1.0f) * 1e-4f;
    }

    const size_t sz_w0 = size_t(hidden_dim) * size_t(in_dim);
    const size_t sz_w1 = size_t(hidden_dim) * size_t(hidden_dim);
    const size_t sz_w2 = 3u * size_t(hidden_dim);

    w0.resize(sz_w0);
    b0.assign(size_t(hidden_dim), 0.05f);
    w1.resize(sz_w1);
    b1.assign(size_t(hidden_dim), 0.05f);
    w2.resize(sz_w2);
    b2.assign(3u, -0.35f);

    const float lim0 = std::sqrt(6.0f / float(in_dim));
    const float lim1 = std::sqrt(6.0f / float(hidden_dim));
    const float lim2 = std::sqrt(3.0f / float(hidden_dim));

    for (size_t i = 0; i < sz_w0; ++i) {
      uint32_t r[4];
      philox4x32_10(uint32_t(i), 0x202u, 0u, 0u, seed, seed ^ 0x85EBCA6Bu, r);
      w0[i] = (2.0f * u32_to_unit_float(r[0]) - 1.0f) * lim0;
    }
    for (size_t i = 0; i < sz_w1; ++i) {
      uint32_t r[4];
      philox4x32_10(uint32_t(i), 0x303u, 0u, 0u, seed, seed ^ 0xC2B2AE35u, r);
      w1[i] = (2.0f * u32_to_unit_float(r[0]) - 1.0f) * lim1;
    }
    for (size_t i = 0; i < sz_w2; ++i) {
      uint32_t r[4];
      philox4x32_10(uint32_t(i), 0x404u, 0u, 0u, seed, seed ^ 0x27D4EB2Fu, r);
      w2[i] = (2.0f * u32_to_unit_float(r[0]) - 1.0f) * lim2;
    }

    m_w0.assign(sz_w0, 0.0f);
    v_w0.assign(sz_w0, 0.0f);
    m_b0.assign(size_t(hidden_dim), 0.0f);
    v_b0.assign(size_t(hidden_dim), 0.0f);
    m_w1.assign(sz_w1, 0.0f);
    v_w1.assign(sz_w1, 0.0f);
    m_b1.assign(size_t(hidden_dim), 0.0f);
    v_b1.assign(size_t(hidden_dim), 0.0f);
    m_w2.assign(sz_w2, 0.0f);
    v_w2.assign(sz_w2, 0.0f);
    m_b2.assign(3u, 0.0f);
    v_b2.assign(3u, 0.0f);
  }

  inline void encode_sample(const float pos[3],
                            const float dir[3],
                            const float nrm[3],
                            float x_in[22],
                            int32_t *out_entry_ids,
                            float *out_corner_w) const
  {
    const float p0 = std::isfinite(pos[0]) ? pos[0] : bmin[0];
    const float p1 = std::isfinite(pos[1]) ? pos[1] : bmin[1];
    const float p2 = std::isfinite(pos[2]) ? pos[2] : bmin[2];
    const float ux = clamp01((p0 - bmin[0]) * inv_extent[0]);
    const float uy = clamp01((p1 - bmin[1]) * inv_extent[1]);
    const float uz = clamp01((p2 - bmin[2]) * inv_extent[2]);
    const uint32_t mask = uint32_t(hashmap_size - 1);

    for (int32_t lv = 0; lv < num_levels; ++lv) {
      const float res = float(level_res[lv]);
      const float gx = ux * res;
      const float gy = uy * res;
      const float gz = uz * res;
      const int32_t ix = int32_t(std::floor(gx));
      const int32_t iy = int32_t(std::floor(gy));
      const int32_t iz = int32_t(std::floor(gz));
      const float fx = gx - float(ix);
      const float fy = gy - float(iy);
      const float fz = gz - float(iz);

      float f0 = 0.0f;
      float f1 = 0.0f;
      const uint32_t level_base = uint32_t(lv) * uint32_t(hashmap_size);
      int32_t c_idx = lv * 8;
      for (int32_t dz = 0; dz < 2; ++dz) {
        const float wz = (dz == 0) ? (1.0f - fz) : fz;
        const uint32_t hz = uint32_t(iz + dz) * 805459861u;
        for (int32_t dy = 0; dy < 2; ++dy) {
          const float wyz = ((dy == 0) ? (1.0f - fy) : fy) * wz;
          const uint32_t hyz = (uint32_t(iy + dy) * 2654435761u) ^ hz;
          for (int32_t dx = 0; dx < 2; ++dx) {
            const float w = ((dx == 0) ? (1.0f - fx) : fx) * wyz;
            const uint32_t h = (uint32_t(ix + dx) * 1u) ^ hyz;
            const uint32_t entry = level_base + (h & mask);
            if (out_entry_ids) {
              out_entry_ids[c_idx] = int32_t(entry);
              out_corner_w[c_idx] = w;
            }
            const size_t idx = size_t(entry) * 2u;
            f0 += w * hash_table[idx + 0u];
            f1 += w * hash_table[idx + 1u];
            ++c_idx;
          }
        }
      }
      x_in[lv * 2 + 0] = f0;
      x_in[lv * 2 + 1] = f1;
    }

    const int32_t base_aux = num_levels * 2;
    x_in[base_aux + 0] = std::isfinite(dir[0]) ? dir[0] : 0.0f;
    x_in[base_aux + 1] = std::isfinite(dir[1]) ? dir[1] : 0.0f;
    x_in[base_aux + 2] = std::isfinite(dir[2]) ? dir[2] : 1.0f;
    x_in[base_aux + 3] = std::isfinite(nrm[0]) ? nrm[0] : 0.0f;
    x_in[base_aux + 4] = std::isfinite(nrm[1]) ? nrm[1] : 0.0f;
    x_in[base_aux + 5] = std::isfinite(nrm[2]) ? nrm[2] : 1.0f;
  }
};

struct NrcRegistry {
  std::mutex mtx;
  int64_t next_handle = 1;
  std::unordered_map<int64_t, std::shared_ptr<NrcInstance>> instances;
};

static NrcRegistry &nrc_registry()
{
  static NrcRegistry reg;
  return reg;
}

static std::shared_ptr<NrcInstance> nrc_lookup(int64_t handle)
{
  NrcRegistry &reg = nrc_registry();
  std::lock_guard<std::mutex> lk(reg.mtx);
  auto it = reg.instances.find(handle);
  if (it == reg.instances.end()) {
    return nullptr;
  }
  return it->second;
}

static inline void adam_update_vec(std::vector<float> &param,
                                   const std::vector<float> &grad,
                                   std::vector<float> &m,
                                   std::vector<float> &v,
                                   float lr,
                                   float beta1,
                                   float beta2,
                                   float inv_bc1,
                                   float inv_bc2,
                                   float eps,
                                   float weight_decay)
{
  const size_t n = param.size();
  for (size_t i = 0; i < n; ++i) {
    const float g = grad[i] + weight_decay * param[i];
    if (!std::isfinite(g)) {
      continue;
    }
    m[i] = beta1 * m[i] + (1.0f - beta1) * g;
    v[i] = beta2 * v[i] + (1.0f - beta2) * g * g;
    const float m_hat = m[i] * inv_bc1;
    const float v_hat = v[i] * inv_bc2;
    param[i] -= lr * m_hat / (std::sqrt(v_hat) + eps);
  }
}

/* ==================== JUPITER-03: CPU SPLAT RENDERER ==================== */

struct CpuProjSurfel {
  float px, py, z;
  float conic_xx, conic_xy, conic_yy;
  float r, g, b;
  float opacity;
  float pad0, pad1;
};

struct CpuProjectedSortItem {
  CpuProjSurfel s;
  int32_t min_tx;
  int32_t max_tx;
  int32_t min_ty;
  int32_t max_ty;
  int32_t orig_idx;
};

static inline void shade_surfel_pbr(const AngeloJupiterSurfel &s,
                                    const float cam_pos[3],
                                    const float L[3],
                                    const float light_rgb[3],
                                    const float env_rgb[3],
                                    float out_rgb[3])
{
  float N[3];
  norm3(s.normal, N);
  const float v_raw[3] = {cam_pos[0] - s.pos[0], cam_pos[1] - s.pos[1], cam_pos[2] - s.pos[2]};
  float V[3];
  norm3(v_raw, V);

  const float r = clampf(s.roughness, 0.04f, 0.99f);
  const float met = clamp01(s.metallic);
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
    const float H_raw[3] = {V[0] + L[0], V[1] + L[1], V[2] + L[2]};
    float H[3];
    norm3(H_raw, H);
    const float NdotH = std::max(N[0] * H[0] + N[1] * H[1] + N[2] * H[2], 0.0f);
    const float VdotH = clamp01(V[0] * H[0] + V[1] * H[1] + V[2] * H[2]);
    const float alpha = r * r;
    const float alpha2 = alpha * alpha;
    const float denom_d = NdotH * NdotH * (alpha2 - 1.0f) + 1.0f;
    const float D = alpha2 / (kPi * denom_d * denom_d);
    const float k_ggx = 0.125f * (r + 1.0f) * (r + 1.0f);
    const float G_V = NdotV / (NdotV * (1.0f - k_ggx) + k_ggx);
    const float G_L = NdotL / (NdotL * (1.0f - k_ggx) + k_ggx);
    const float spec_scalar = (D * G_V * G_L) / (4.0f * NdotV);
    const float omv = 1.0f - VdotH;
    const float omv2 = omv * omv;
    const float omv5 = omv2 * omv2 * omv;
    const float nl_pi = NdotL * kInvPi;
    for (int c = 0; c < 3; ++c) {
      const float F = F0[c] + (1.0f - F0[c]) * omv5;
      const float spec = spec_scalar * F;
      const float diff = (1.0f - F) * (1.0f - met) * s.albedo[c] * nl_pi;
      out_rgb[c] += (diff + spec) * light_rgb[c];
    }
  }
}

static int32_t cpu_splat_render(const AngeloJupiterSurfel *surfels,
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
                                float *out_rgb,
                                float *out_depth)
{
  size_t total_pix = 0u, rgb_elems = 0u, rgb_bytes = 0u;
  if (width <= 0 || height <= 0 ||
      !checked_mul_size(size_t(width), size_t(height), total_pix) ||
      total_pix > 67108864u ||
      !checked_mul_size(total_pix, 3u, rgb_elems) ||
      !checked_mul_size(rgb_elems, sizeof(float), rgb_bytes))
  {
    return -1;
  }
  if (num_surfels == 0 || !surfels) {
    std::memset(out_rgb, 0, rgb_bytes);
    if (out_depth) {
      std::memset(out_depth, 0, total_pix * sizeof(float));
    }
    return ANGELO_GPUSIM_BACKEND_CPU;
  }

  float cam_fwd[3], cam_right[3], cam_up[3], L[3];
  norm3(cam_fwd_in, cam_fwd);
  norm3(cam_right_in, cam_right);
  norm3(cam_up_in, cam_up);
  norm3(light_dir_in, L);

  const int64_t tx64 = (int64_t(width) + 15LL) / 16LL;
  const int64_t ty64 = (int64_t(height) + 15LL) / 16LL;
  if (tx64 <= 0 || ty64 <= 0 || tx64 * ty64 > 16777216LL) {
    return -1;
  }
  const int32_t tiles_x = int32_t(tx64);
  const int32_t tiles_y = int32_t(ty64);
  const int32_t num_tiles = int32_t(tx64 * ty64);
  const float thx = std::max(tan_half_fov_x, 1e-4f);
  const float thy = std::max(tan_half_fov_y, 1e-4f);
  const float fx = 0.5f * float(width) / thx;
  const float fy = 0.5f * float(height) / thy;

  std::vector<CpuProjectedSortItem> items;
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

    float N[3], T[3], B[3];
    norm3(s.normal, N);
    build_onb(N, T, B);

    const float s0 = std::max(s.scale[0], 1e-5f);
    const float s1 = std::max(s.scale[1], 1e-5f);
    const float a0x = s0 * T[0], a0y = s0 * T[1], a0z = s0 * T[2];
    const float a1x = s1 * B[0], a1y = s1 * B[1], a1z = s1 * B[2];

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

    CpuProjectedSortItem it{};
    it.s.px = px;
    it.s.py = py;
    it.s.z = z;
    it.s.conic_xx = float(cov_yy * inv_det);
    it.s.conic_xy = float(-cov_xy * inv_det);
    it.s.conic_yy = float(cov_xx * inv_det);
    float rgb[3];
    shade_surfel_pbr(s, cam_pos, L, light_rgb, env_rgb, rgb);
    it.s.r = std::isfinite(rgb[0]) ? rgb[0] : 0.0f;
    it.s.g = std::isfinite(rgb[1]) ? rgb[1] : 0.0f;
    it.s.b = std::isfinite(rgb[2]) ? rgb[2] : 0.0f;
    it.s.opacity = clamp01(s.opacity);
    it.s.pad0 = 0.0f;
    it.s.pad1 = 0.0f;
    it.min_tx = std::max<int32_t>(0, min_x >> 4);
    it.max_tx = std::min<int32_t>(tiles_x - 1, max_x >> 4);
    it.min_ty = std::max<int32_t>(0, min_y >> 4);
    it.max_ty = std::min<int32_t>(tiles_y - 1, max_y >> 4);
    it.orig_idx = i;
    items.push_back(it);
  }

  if (items.empty()) {
    std::memset(out_rgb, 0, rgb_bytes);
    if (out_depth) {
      std::memset(out_depth, 0, total_pix * sizeof(float));
    }
    return ANGELO_GPUSIM_BACKEND_CPU;
  }

  std::sort(items.begin(), items.end(), [](const CpuProjectedSortItem &a, const CpuProjectedSortItem &b) {
    if (a.s.z != b.s.z) {
      return a.s.z < b.s.z;
    }
    return a.orig_idx < b.orig_idx;
  });

  const int32_t n_vis = int32_t(items.size());
  std::vector<CpuProjSurfel> proj(static_cast<size_t>(n_vis));
  std::vector<uint64_t> counts(size_t(num_tiles), 0ULL);
  for (int32_t i = 0; i < n_vis; ++i) {
    proj[size_t(i)] = items[size_t(i)].s;
    for (int32_t ty = items[size_t(i)].min_ty; ty <= items[size_t(i)].max_ty; ++ty) {
      const size_t row = size_t(ty) * size_t(tiles_x);
      for (int32_t tx = items[size_t(i)].min_tx; tx <= items[size_t(i)].max_tx; ++tx) {
        counts[row + size_t(tx)] += 1ULL;
      }
    }
  }

  constexpr uint64_t kMaxTileRefs = 64ULL * 1024ULL * 1024ULL;
  std::vector<size_t> tile_offsets(size_t(num_tiles) + 1u, 0u);
  uint64_t total_refs64 = 0ULL;
  for (int32_t t = 0; t < num_tiles; ++t) {
    if (total_refs64 > kMaxTileRefs || counts[size_t(t)] > kMaxTileRefs - total_refs64) {
      return -21;
    }
    tile_offsets[size_t(t)] = size_t(total_refs64);
    total_refs64 += counts[size_t(t)];
  }
  tile_offsets[size_t(num_tiles)] = size_t(total_refs64);

  std::vector<int32_t> tile_indices(size_t(std::max<uint64_t>(total_refs64, 1ULL)));
  std::vector<size_t> cursor(tile_offsets.begin(), tile_offsets.begin() + num_tiles);
  for (int32_t i = 0; i < n_vis; ++i) {
    for (int32_t ty = items[size_t(i)].min_ty; ty <= items[size_t(i)].max_ty; ++ty) {
      const size_t row = size_t(ty) * size_t(tiles_x);
      for (int32_t tx = items[size_t(i)].min_tx; tx <= items[size_t(i)].max_tx; ++tx) {
        const size_t t = row + size_t(tx);
        tile_indices[cursor[t]++] = i;
      }
    }
  }

  angelo_gpu_sim::parallel_for(
      num_tiles,
      [&](int32_t t_beg, int32_t t_end) {
        for (int32_t tile_id = t_beg; tile_id < t_end; ++tile_id) {
          const int32_t tx = tile_id % tiles_x;
          const int32_t ty = tile_id / tiles_x;
          const int32_t x0 = tx * 16;
          const int32_t y0 = ty * 16;
          const int32_t x1 = x0 + std::min<int32_t>(16, width - x0);
          const int32_t y1 = y0 + std::min<int32_t>(16, height - y0);
          const size_t beg = tile_offsets[size_t(tile_id)];
          const size_t end = tile_offsets[size_t(tile_id) + 1u];

          for (int32_t y = y0; y < y1; ++y) {
            const float fy_p = float(y) + 0.5f;
            for (int32_t x = x0; x < x1; ++x) {
              const float fx_p = float(x) + 0.5f;
              float T = 1.0f;
              float acc_r = 0.0f, acc_g = 0.0f, acc_b = 0.0f;
              float acc_d = 0.0f, acc_w = 0.0f;

              for (size_t k = beg; k < end; ++k) {
                const CpuProjSurfel &s = proj[size_t(tile_indices[k])];
                const float dx = fx_p - s.px;
                const float dy = fy_p - s.py;
                const float power =
                    0.5f * (s.conic_xx * dx * dx + 2.0f * s.conic_xy * dx * dy + s.conic_yy * dy * dy);
                if (power > 4.0f) {
                  continue;
                }
                const float alpha = std::min(0.99f, s.opacity * std::exp(-power));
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
              if (out_depth) {
                out_depth[pix] = (acc_w > 1e-6f) ? (acc_d / acc_w) : 0.0f;
              }
            }
          }
        }
      },
      1);

  return ANGELO_GPUSIM_BACKEND_CPU;
}

static inline uint32_t quantize_normal_cone(const float n[3], int32_t mode)
{
  if (mode <= 0) {
    return 0u;
  }
  const float ax = std::fabs(n[0]);
  const float ay = std::fabs(n[1]);
  const float az = std::fabs(n[2]);
  uint32_t face = 0u;
  float u = 0.0f, v = 0.0f;
  if (ax >= ay && ax >= az) {
    face = (n[0] >= 0.0f) ? 0u : 1u;
    const float inv = 1.0f / std::max(ax, 1e-6f);
    u = n[1] * inv;
    v = n[2] * inv;
  }
  else if (ay >= az) {
    face = (n[1] >= 0.0f) ? 2u : 3u;
    const float inv = 1.0f / std::max(ay, 1e-6f);
    u = n[0] * inv;
    v = n[2] * inv;
  }
  else {
    face = (n[2] >= 0.0f) ? 4u : 5u;
    const float inv = 1.0f / std::max(az, 1e-6f);
    u = n[0] * inv;
    v = n[1] * inv;
  }
  if (mode == 1) {
    return face;
  }
  const uint32_t bu = (u >= 0.0f) ? 1u : 0u;
  const uint32_t bv = (v >= 0.0f) ? 1u : 0u;
  return (face << 2u) | (bu << 1u) | bv;
}

static inline uint64_t pack_lod_key(int32_t band, int32_t ix, int32_t iy, int32_t iz, uint32_t nbin)
{
  uint64_t h = uint64_t(uint32_t(band) & 0xFu);
  h = (h * 0x9E3779B97F4A7C15ULL) ^ uint64_t(uint32_t(ix));
  h = (h * 0xBF58476D1CE4E5B9ULL) ^ uint64_t(uint32_t(iy));
  h = (h * 0x94D049BB133111EBULL) ^ uint64_t(uint32_t(iz));
  h = (h * 0xD6E8FEB86659FD93ULL) ^ uint64_t(nbin);
  h ^= (h >> 30u);
  return h;
}

}  // namespace

/* ==================== C API IMPLEMENTATIONS ==================== */

extern "C" {

int32_t angelo_jupiter_photon_adjoint_eval(const float *gbuf_pos_xyz,
                                           const float *gbuf_nrm_xyz,
                                           const float *gbuf_view_xyz,
                                           const float *gbuf_mask,
                                           const float *target_rgb,
                                           int32_t num_pixels,
                                           const float params[16],
                                           int32_t spp,
                                           uint32_t seed,
                                           float *out_rendered_rgb,
                                           float *out_loss,
                                           float out_grads[16],
                                           int32_t backend)
{
  if (!gbuf_pos_xyz || !gbuf_nrm_xyz || !gbuf_view_xyz || !params || num_pixels <= 0) {
    return -1;
  }
  for (int k = 0; k < 16; ++k) {
    if (!std::isfinite(params[k])) {
      return -1;
    }
  }

  try {
  const int32_t eff_spp = std::max<int32_t>(1, spp);

  if (eff_spp == 1) {
#ifdef __APPLE__
    const bool want_metal = (backend == ANGELO_GPUSIM_BACKEND_METAL) ||
                            (backend == ANGELO_GPUSIM_BACKEND_AUTO && num_pixels >= 8192);
    if (want_metal && angelo_jupiter_metal_render_available()) {
      const int32_t rc = angelo_jupiter_metal_photon_adjoint_eval(gbuf_pos_xyz,
                                                                  gbuf_nrm_xyz,
                                                                  gbuf_view_xyz,
                                                                  gbuf_mask,
                                                                  target_rgb,
                                                                  num_pixels,
                                                                  params,
                                                                  out_rendered_rgb,
                                                                  out_loss,
                                                                  out_grads);
      if (rc == ANGELO_GPUSIM_BACKEND_METAL) {
        return rc;
      }
    }
#endif
#ifdef ANGELO_GPUSIM_HAS_CUDA
    const bool want_cuda = (backend == ANGELO_GPUSIM_BACKEND_CUDA) ||
                           (backend == ANGELO_GPUSIM_BACKEND_AUTO && num_pixels >= 65536);
    if (want_cuda && angelo_jupiter_cuda_render_available()) {
      const int32_t rc = angelo_jupiter_cuda_photon_adjoint_eval(gbuf_pos_xyz,
                                                                 gbuf_nrm_xyz,
                                                                 gbuf_view_xyz,
                                                                 gbuf_mask,
                                                                 target_rgb,
                                                                 num_pixels,
                                                                 params,
                                                                 out_rendered_rgb,
                                                                 out_loss,
                                                                 out_grads);
      if (rc == ANGELO_GPUSIM_BACKEND_CUDA) {
        return rc;
      }
    }
#endif
  }

  (void)backend;
  return cpu_photon_adjoint_eval(gbuf_pos_xyz,
                                 gbuf_nrm_xyz,
                                 gbuf_view_xyz,
                                 gbuf_mask,
                                 target_rgb,
                                 num_pixels,
                                 params,
                                 eff_spp,
                                 seed,
                                 out_rendered_rgb,
                                 out_loss,
                                 out_grads);
  }
  catch (...) {
    return -99;
  }
}

int32_t angelo_jupiter_photon_adjoint_optimize(const float *gbuf_pos_xyz,
                                               const float *gbuf_nrm_xyz,
                                               const float *gbuf_view_xyz,
                                               const float *gbuf_mask,
                                               const float *target_rgb,
                                               int32_t num_pixels,
                                               float inout_params[16],
                                               const int32_t optimize_mask[16],
                                               int32_t steps,
                                               float learning_rate,
                                               int32_t spp,
                                               uint32_t seed,
                                               float *out_initial_loss,
                                               float *out_final_loss,
                                               float *out_rendered_rgb,
                                               int32_t backend)
{
  if (!gbuf_pos_xyz || !gbuf_nrm_xyz || !gbuf_view_xyz || !target_rgb || !inout_params ||
      num_pixels <= 0 || steps < 0 || !std::isfinite(learning_rate) || !(learning_rate > 0.0f))
  {
    return -1;
  }

  try {
  const int32_t eff_spp = std::max<int32_t>(1, spp);
  double m[16] = {};
  double v[16] = {};
  constexpr double kBeta1 = 0.9;
  constexpr double kBeta2 = 0.999;
  constexpr double kEps = 1e-8;
  double beta1_t = 1.0;
  double beta2_t = 1.0;

  float init_loss = 0.0f;
  float cur_loss = 0.0f;
  float best_loss = std::numeric_limits<float>::infinity();
  float best_params[16];
  for (int k = 0; k < 16; ++k) {
    best_params[k] = inout_params[k];
  }
  float grads[16] = {};
  int32_t used_backend = ANGELO_GPUSIM_BACKEND_CPU;

  if (steps == 0) {
    used_backend = angelo_jupiter_photon_adjoint_eval(gbuf_pos_xyz,
                                                      gbuf_nrm_xyz,
                                                      gbuf_view_xyz,
                                                      gbuf_mask,
                                                      target_rgb,
                                                      num_pixels,
                                                      inout_params,
                                                      eff_spp,
                                                      seed,
                                                      out_rendered_rgb,
                                                      &cur_loss,
                                                      nullptr,
                                                      backend);
    if (used_backend < 0) {
      return used_backend;
    }
    if (out_initial_loss) {
      *out_initial_loss = cur_loss;
    }
    if (out_final_loss) {
      *out_final_loss = cur_loss;
    }
    return used_backend;
  }

  for (int32_t step = 0; step < steps; ++step) {
    used_backend = angelo_jupiter_photon_adjoint_eval(gbuf_pos_xyz,
                                                      gbuf_nrm_xyz,
                                                      gbuf_view_xyz,
                                                      gbuf_mask,
                                                      target_rgb,
                                                      num_pixels,
                                                      inout_params,
                                                      eff_spp,
                                                      seed + uint32_t(step) * 7919u,
                                                      nullptr,
                                                      &cur_loss,
                                                      grads,
                                                      backend);
    if (used_backend < 0) {
      return used_backend;
    }
    if (step == 0) {
      init_loss = cur_loss;
    }
    if (std::isfinite(cur_loss) && cur_loss < best_loss) {
      best_loss = cur_loss;
      for (int k = 0; k < 16; ++k) {
        best_params[k] = inout_params[k];
      }
    }

    beta1_t *= kBeta1;
    beta2_t *= kBeta2;
    const double inv_bc1 = 1.0 / (1.0 - beta1_t);
    const double inv_bc2 = 1.0 / (1.0 - beta2_t);
    const double cos_fac =
        0.15 + 0.85 * 0.5 * (1.0 + std::cos(double(kPi) * double(step) / double(std::max<int32_t>(steps, 1))));
    const double lr_t = double(learning_rate) * cos_fac;

    for (int k = 0; k < 16; ++k) {
      if (optimize_mask && optimize_mask[k] == 0) {
        continue;
      }
      const double g = double(grads[k]);
      if (!std::isfinite(g)) {
        continue;
      }
      m[k] = kBeta1 * m[k] + (1.0 - kBeta1) * g;
      v[k] = kBeta2 * v[k] + (1.0 - kBeta2) * g * g;
      const double m_hat = m[k] * inv_bc1;
      const double v_hat = v[k] * inv_bc2;
      inout_params[k] -= float(lr_t * m_hat / (std::sqrt(v_hat) + kEps));
    }

    clamp_adjoint_params(inout_params, optimize_mask);
  }

  /* Final evaluation with updated parameters; keep strictly best iterate to avoid overshoot. */
  used_backend = angelo_jupiter_photon_adjoint_eval(gbuf_pos_xyz,
                                                    gbuf_nrm_xyz,
                                                    gbuf_view_xyz,
                                                    gbuf_mask,
                                                    target_rgb,
                                                    num_pixels,
                                                    inout_params,
                                                    eff_spp,
                                                    seed + uint32_t(steps) * 7919u,
                                                    out_rendered_rgb,
                                                    &cur_loss,
                                                    nullptr,
                                                    backend);
  if (used_backend < 0) {
    return used_backend;
  }
  if (std::isfinite(best_loss) && (!std::isfinite(cur_loss) || best_loss < cur_loss)) {
    for (int k = 0; k < 16; ++k) {
      inout_params[k] = best_params[k];
    }
    used_backend = angelo_jupiter_photon_adjoint_eval(gbuf_pos_xyz,
                                                      gbuf_nrm_xyz,
                                                      gbuf_view_xyz,
                                                      gbuf_mask,
                                                      target_rgb,
                                                      num_pixels,
                                                      inout_params,
                                                      eff_spp,
                                                      seed + uint32_t(steps) * 7919u,
                                                      out_rendered_rgb,
                                                      &cur_loss,
                                                      nullptr,
                                                      backend);
    if (used_backend < 0) {
      return used_backend;
    }
  }

  if (out_initial_loss) {
    *out_initial_loss = init_loss;
  }
  if (out_final_loss) {
    *out_final_loss = cur_loss;
  }
  return used_backend;
  }
  catch (...) {
    return -99;
  }
}

/* ==================== JUPITER-02: NEURAL RADIANCE CACHE ==================== */

int64_t angelo_jupiter_nrc_create(const float bmin[3],
                                  const float bmax[3],
                                  int32_t num_levels,
                                  int32_t hashmap_size_log2,
                                  int32_t hidden_dim,
                                  uint32_t seed)
{
  if (!bmin || !bmax) {
    return -1;
  }
  for (int a = 0; a < 3; ++a) {
    if (!std::isfinite(bmin[a]) || !std::isfinite(bmax[a])) {
      return -1;
    }
  }

  try {
  auto inst = std::make_shared<NrcInstance>();
  inst->num_levels = std::clamp<int32_t>(num_levels, 2, 8);
  const int32_t log2_sz = std::clamp<int32_t>(hashmap_size_log2, 8, 16);
  inst->hashmap_size = 1 << log2_sz;
  inst->hidden_dim = (hidden_dim > 24) ? 32 : 16;
  inst->in_dim = inst->num_levels * 2 + 6;

  for (int a = 0; a < 3; ++a) {
    const float lo = std::min(bmin[a], bmax[a]);
    const float hi = std::max(bmin[a], bmax[a]);
    inst->bmin[a] = lo;
    inst->inv_extent[a] = 1.0f / std::max(hi - lo, 1e-6f);
  }
  for (int l = 0; l < 8; ++l) {
    if (l < inst->num_levels) {
      const float t = float(l) / float(std::max(1, inst->num_levels - 1));
      inst->level_res[l] = int32_t(std::floor(4.0f * std::exp2(5.0f * t) + 1e-4f));
    }
    else {
      inst->level_res[l] = 4;
    }
  }
  inst->init_weights(seed);

  NrcRegistry &reg = nrc_registry();
  std::lock_guard<std::mutex> lk(reg.mtx);
  if (reg.next_handle == std::numeric_limits<int64_t>::max()) {
    return -3;
  }
  const int64_t handle = reg.next_handle++;
  reg.instances.emplace(handle, std::move(inst));
  return handle;
  }
  catch (...) {
    return -99;
  }
}

int32_t angelo_jupiter_nrc_destroy(int64_t handle)
{
  if (handle <= 0) {
    return -1;
  }
  std::shared_ptr<NrcInstance> removed;
  {
    NrcRegistry &reg = nrc_registry();
    std::lock_guard<std::mutex> lk(reg.mtx);
    auto it = reg.instances.find(handle);
    if (it == reg.instances.end()) {
      return -2;
    }
    removed = std::move(it->second);
    reg.instances.erase(it);
  }
  return 0;
}

int32_t angelo_jupiter_nrc_reset(int64_t handle, uint32_t seed)
{
  try {
    auto inst = nrc_lookup(handle);
    if (!inst) {
      return -2;
    }
    std::lock_guard<std::mutex> lk(inst->mtx);
    inst->init_weights(seed);
    return 0;
  }
  catch (...) {
    return -99;
  }
}

int32_t angelo_jupiter_nrc_train_batch(int64_t handle,
                                       const float *pos_xyz,
                                       const float *dir_xyz,
                                       const float *nrm_xyz,
                                       const float *target_rgb,
                                       int32_t num_samples,
                                       float learning_rate,
                                       float *out_loss,
                                       int32_t backend)
{
  (void)backend;
  if (!pos_xyz || !dir_xyz || !nrm_xyz || !target_rgb || num_samples <= 0 ||
      !std::isfinite(learning_rate) || !(learning_rate > 0.0f))
  {
    return -1;
  }
  try {
  auto inst = nrc_lookup(handle);
  if (!inst) {
    return -2;
  }

  std::lock_guard<std::mutex> lk(inst->mtx);

  const int32_t H = inst->hidden_dim;
  const int32_t D = inst->in_dim;
  const int32_t L = inst->num_levels;

  std::vector<float> g_w0(inst->w0.size(), 0.0f);
  std::vector<float> g_b0(inst->b0.size(), 0.0f);
  std::vector<float> g_w1(inst->w1.size(), 0.0f);
  std::vector<float> g_b1(inst->b1.size(), 0.0f);
  std::vector<float> g_w2(inst->w2.size(), 0.0f);
  std::vector<float> g_b2(inst->b2.size(), 0.0f);

  inst->touched_entries.clear();
  if (++inst->cur_stamp == 0u) {
    std::fill(inst->hash_stamp.begin(), inst->hash_stamp.end(), 0u);
    inst->cur_stamp = 1u;
  }
  const uint32_t stamp = inst->cur_stamp;

  double total_loss = 0.0;
  int32_t valid_samples = 0;

  /* Pre-count valid samples (pos, dir, nrm, target all finite) so gradient scaling matches exact MSE. */
  auto sample_valid = [&](int32_t s) -> bool {
    const size_t b3 = size_t(s) * 3u;
    return std::isfinite(pos_xyz[b3]) && std::isfinite(pos_xyz[b3 + 1u]) &&
           std::isfinite(pos_xyz[b3 + 2u]) && std::isfinite(dir_xyz[b3]) &&
           std::isfinite(dir_xyz[b3 + 1u]) && std::isfinite(dir_xyz[b3 + 2u]) &&
           std::isfinite(nrm_xyz[b3]) && std::isfinite(nrm_xyz[b3 + 1u]) &&
           std::isfinite(nrm_xyz[b3 + 2u]) && std::isfinite(target_rgb[b3]) &&
           std::isfinite(target_rgb[b3 + 1u]) && std::isfinite(target_rgb[b3 + 2u]);
  };
  for (int32_t s = 0; s < num_samples; ++s) {
    if (sample_valid(s)) {
      ++valid_samples;
    }
  }
  if (valid_samples <= 0) {
    if (out_loss) {
      *out_loss = 0.0f;
    }
    return ANGELO_GPUSIM_BACKEND_CPU;
  }

  const float grad_scale = 2.0f / (3.0f * float(valid_samples));

  float x_in[22];
  int32_t entry_ids[64];
  float corner_w[64];
  float h0[32];
  float h1[32];
  float d_h1[32];
  float d_h0[32];
  float d_x[22];

  for (int32_t s = 0; s < num_samples; ++s) {
    const size_t b3 = size_t(s) * 3u;
    const float *pos = pos_xyz + b3;
    const float *dir = dir_xyz + b3;
    const float *nrm = nrm_xyz + b3;
    const float *tgt = target_rgb + b3;
    if (!sample_valid(s)) {
      continue;
    }

    inst->encode_sample(pos, dir, nrm, x_in, entry_ids, corner_w);

    /* Forward Layer 0 (ReLU) */
    for (int32_t j = 0; j < H; ++j) {
      float acc = inst->b0[size_t(j)];
      const float *row = inst->w0.data() + size_t(j) * size_t(D);
      for (int32_t k = 0; k < D; ++k) {
        acc += row[k] * x_in[k];
      }
      h0[j] = (acc > 0.0f) ? acc : 0.0f;
    }

    /* Forward Layer 1 (ReLU) */
    for (int32_t j = 0; j < H; ++j) {
      float acc = inst->b1[size_t(j)];
      const float *row = inst->w1.data() + size_t(j) * size_t(H);
      for (int32_t k = 0; k < H; ++k) {
        acc += row[k] * h0[k];
      }
      h1[j] = (acc > 0.0f) ? acc : 0.0f;
    }

    /* Forward Layer 2 (Softplus) + Loss */
    float d_z2[3];
    for (int32_t c = 0; c < 3; ++c) {
      float acc = inst->b2[size_t(c)];
      const float *row = inst->w2.data() + size_t(c) * size_t(H);
      for (int32_t k = 0; k < H; ++k) {
        acc += row[k] * h1[k];
      }
      const float pred = softplus(acc);
      const float err = pred - tgt[c];
      total_loss += double(err) * double(err);
      d_z2[c] = grad_scale * err * sigmoid(acc);
    }

    /* Backward Layer 2 */
    for (int32_t k = 0; k < H; ++k) {
      d_h1[k] = 0.0f;
    }
    for (int32_t c = 0; c < 3; ++c) {
      g_b2[size_t(c)] += d_z2[c];
      float *gw_row = g_w2.data() + size_t(c) * size_t(H);
      const float *w_row = inst->w2.data() + size_t(c) * size_t(H);
      const float dz = d_z2[c];
      for (int32_t k = 0; k < H; ++k) {
        gw_row[k] += dz * h1[k];
        d_h1[k] += dz * w_row[k];
      }
    }

    /* Backward Layer 1 */
    for (int32_t k = 0; k < H; ++k) {
      d_h0[k] = 0.0f;
    }
    for (int32_t j = 0; j < H; ++j) {
      const float dz = (h1[j] > 0.0f) ? d_h1[j] : 0.0f;
      if (dz == 0.0f) {
        continue;
      }
      g_b1[size_t(j)] += dz;
      float *gw_row = g_w1.data() + size_t(j) * size_t(H);
      const float *w_row = inst->w1.data() + size_t(j) * size_t(H);
      for (int32_t k = 0; k < H; ++k) {
        gw_row[k] += dz * h0[k];
        d_h0[k] += dz * w_row[k];
      }
    }

    /* Backward Layer 0 */
    const int32_t hash_dim = L * 2;
    for (int32_t k = 0; k < hash_dim; ++k) {
      d_x[k] = 0.0f;
    }
    for (int32_t j = 0; j < H; ++j) {
      const float dz = (h0[j] > 0.0f) ? d_h0[j] : 0.0f;
      if (dz == 0.0f) {
        continue;
      }
      g_b0[size_t(j)] += dz;
      float *gw_row = g_w0.data() + size_t(j) * size_t(D);
      const float *w_row = inst->w0.data() + size_t(j) * size_t(D);
      for (int32_t k = 0; k < D; ++k) {
        gw_row[k] += dz * x_in[k];
      }
      for (int32_t k = 0; k < hash_dim; ++k) {
        d_x[k] += dz * w_row[k];
      }
    }

    /* Backward into trilinear hash grid */
    for (int32_t lv = 0; lv < L; ++lv) {
      const float dx0 = d_x[lv * 2 + 0];
      const float dx1 = d_x[lv * 2 + 1];
      const int32_t c_base = lv * 8;
      for (int32_t c = 0; c < 8; ++c) {
        const float w = corner_w[c_base + c];
        if (w == 0.0f) {
          continue;
        }
        const int32_t entry = entry_ids[c_base + c];
        const size_t idx = size_t(entry) * 2u;
        if (inst->hash_stamp[size_t(entry)] != stamp) {
          inst->hash_stamp[size_t(entry)] = stamp;
          inst->hash_grad[idx + 0u] = 0.0f;
          inst->hash_grad[idx + 1u] = 0.0f;
          inst->touched_entries.push_back(entry);
        }
        inst->hash_grad[idx + 0u] += w * dx0;
        inst->hash_grad[idx + 1u] += w * dx1;
      }
    }
  }

  /* Adam update on MLP weights (Instant-NGP online beta1=0.9, beta2=0.99). */
  constexpr float kBeta1 = 0.9f;
  constexpr float kBeta2 = 0.99f;
  constexpr float kEps = 1e-8f;
  inst->mlp_step += 1u;
  const float inv_bc1 = 1.0f / (1.0f - std::pow(kBeta1, float(inst->mlp_step)));
  const float inv_bc2 = 1.0f / (1.0f - std::pow(kBeta2, float(inst->mlp_step)));

  adam_update_vec(inst->w0, g_w0, inst->m_w0, inst->v_w0, learning_rate, kBeta1, kBeta2, inv_bc1, inv_bc2, kEps, 1e-6f);
  adam_update_vec(inst->b0, g_b0, inst->m_b0, inst->v_b0, learning_rate, kBeta1, kBeta2, inv_bc1, inv_bc2, kEps, 0.0f);
  adam_update_vec(inst->w1, g_w1, inst->m_w1, inst->v_w1, learning_rate, kBeta1, kBeta2, inv_bc1, inv_bc2, kEps, 1e-6f);
  adam_update_vec(inst->b1, g_b1, inst->m_b1, inst->v_b1, learning_rate, kBeta1, kBeta2, inv_bc1, inv_bc2, kEps, 0.0f);
  adam_update_vec(inst->w2, g_w2, inst->m_w2, inst->v_w2, learning_rate, kBeta1, kBeta2, inv_bc1, inv_bc2, kEps, 1e-6f);
  adam_update_vec(inst->b2, g_b2, inst->m_b2, inst->v_b2, learning_rate, kBeta1, kBeta2, inv_bc1, inv_bc2, kEps, 0.0f);

  /* Sparse Adam update on touched hash-grid entries + immediate gradient clear. */
  for (int32_t entry : inst->touched_entries) {
    uint32_t &st_ref = inst->hash_step[size_t(entry)];
    if (st_ref < std::numeric_limits<uint32_t>::max()) {
      ++st_ref;
    }
    const uint32_t st = st_ref;
    const float h_bc1 = 1.0f / (1.0f - std::pow(kBeta1, float(std::min<uint32_t>(st, 100000u))));
    const float h_bc2 = 1.0f / (1.0f - std::pow(kBeta2, float(std::min<uint32_t>(st, 100000u))));
    const size_t base = size_t(entry) * 2u;
    for (size_t f = 0; f < 2u; ++f) {
      const float g = inst->hash_grad[base + f];
      inst->hash_grad[base + f] = 0.0f;
      if (!std::isfinite(g)) {
        continue;
      }
      inst->hash_m[base + f] = kBeta1 * inst->hash_m[base + f] + (1.0f - kBeta1) * g;
      inst->hash_v[base + f] = kBeta2 * inst->hash_v[base + f] + (1.0f - kBeta2) * g * g;
      const float m_hat = inst->hash_m[base + f] * h_bc1;
      const float v_hat = inst->hash_v[base + f] * h_bc2;
      inst->hash_table[base + f] -= learning_rate * m_hat / (std::sqrt(v_hat) + kEps);
    }
  }

  if (out_loss) {
    *out_loss = float(total_loss / (3.0 * double(valid_samples)));
  }
  return ANGELO_GPUSIM_BACKEND_CPU;
  }
  catch (...) {
    return -99;
  }
}

int32_t angelo_jupiter_nrc_query_batch(int64_t handle,
                                       const float *pos_xyz,
                                       const float *dir_xyz,
                                       const float *nrm_xyz,
                                       int32_t num_queries,
                                       float *out_rgb,
                                       int32_t backend)
{
  if (!pos_xyz || !dir_xyz || !nrm_xyz || !out_rgb || num_queries <= 0) {
    return -1;
  }
  try {
  auto inst = nrc_lookup(handle);
  if (!inst) {
    return -2;
  }

  std::lock_guard<std::mutex> lk(inst->mtx);

#ifdef __APPLE__
  const bool want_metal = (backend == ANGELO_GPUSIM_BACKEND_METAL) ||
                          (backend == ANGELO_GPUSIM_BACKEND_AUTO && num_queries >= 4096);
  if (want_metal && angelo_jupiter_metal_render_available()) {
    const int32_t rc = angelo_jupiter_metal_nrc_query(inst->hash_table.data(),
                                                      inst->num_levels,
                                                      inst->hashmap_size,
                                                      inst->bmin,
                                                      inst->inv_extent,
                                                      inst->w0.data(),
                                                      inst->b0.data(),
                                                      inst->w1.data(),
                                                      inst->b1.data(),
                                                      inst->w2.data(),
                                                      inst->b2.data(),
                                                      inst->hidden_dim,
                                                      pos_xyz,
                                                      dir_xyz,
                                                      nrm_xyz,
                                                      num_queries,
                                                      out_rgb);
    if (rc == ANGELO_GPUSIM_BACKEND_METAL) {
      return rc;
    }
  }
#endif

#ifdef ANGELO_GPUSIM_HAS_CUDA
  const bool want_cuda = (backend == ANGELO_GPUSIM_BACKEND_CUDA) ||
                         (backend == ANGELO_GPUSIM_BACKEND_AUTO && num_queries >= 32768);
  if (want_cuda && angelo_jupiter_cuda_render_available()) {
    const int32_t rc = angelo_jupiter_cuda_nrc_query(inst->hash_table.data(),
                                                     inst->num_levels,
                                                     inst->hashmap_size,
                                                     inst->bmin,
                                                     inst->inv_extent,
                                                     inst->w0.data(),
                                                     inst->b0.data(),
                                                     inst->w1.data(),
                                                     inst->b1.data(),
                                                     inst->w2.data(),
                                                     inst->b2.data(),
                                                     inst->hidden_dim,
                                                     pos_xyz,
                                                     dir_xyz,
                                                     nrm_xyz,
                                                     num_queries,
                                                     out_rgb);
    if (rc == ANGELO_GPUSIM_BACKEND_CUDA) {
      return rc;
    }
  }
#endif

  (void)backend;
  const int32_t H = inst->hidden_dim;
  const int32_t D = inst->in_dim;

  angelo_gpu_sim::parallel_for(
      num_queries,
      [&](int32_t q_beg, int32_t q_end) {
        float x_in[22];
        float h0[32];
        float h1[32];
        for (int32_t q = q_beg; q < q_end; ++q) {
          const size_t b3 = size_t(q) * 3u;
          inst->encode_sample(pos_xyz + b3, dir_xyz + b3, nrm_xyz + b3, x_in, nullptr, nullptr);

          for (int32_t j = 0; j < H; ++j) {
            float acc = inst->b0[size_t(j)];
            const float *row = inst->w0.data() + size_t(j) * size_t(D);
            for (int32_t k = 0; k < D; ++k) {
              acc += row[k] * x_in[k];
            }
            h0[j] = (acc > 0.0f) ? acc : 0.0f;
          }

          for (int32_t j = 0; j < H; ++j) {
            float acc = inst->b1[size_t(j)];
            const float *row = inst->w1.data() + size_t(j) * size_t(H);
            for (int32_t k = 0; k < H; ++k) {
              acc += row[k] * h0[k];
            }
            h1[j] = (acc > 0.0f) ? acc : 0.0f;
          }

          for (int32_t c = 0; c < 3; ++c) {
            float acc = inst->b2[size_t(c)];
            const float *row = inst->w2.data() + size_t(c) * size_t(H);
            for (int32_t k = 0; k < H; ++k) {
              acc += row[k] * h1[k];
            }
            out_rgb[b3 + size_t(c)] = softplus(acc);
          }
        }
      },
      256);

  return ANGELO_GPUSIM_BACKEND_CPU;
  }
  catch (...) {
    return -99;
  }
}

int32_t angelo_jupiter_restir_spatial_reuse(const float *pos_xyz,
                                            const float *nrm_xyz,
                                            const float *cand_rgb,
                                            const float *cand_weight,
                                            int32_t width,
                                            int32_t height,
                                            int32_t radius,
                                            int32_t num_neighbors,
                                            uint32_t seed,
                                            float *out_rgb,
                                            float *out_weight,
                                            int32_t backend)
{
  (void)backend;
  if (!pos_xyz || !nrm_xyz || !cand_rgb || !out_rgb || width <= 0 || height <= 0) {
    return -1;
  }
  size_t total_pix = 0u, rgb_elems = 0u, rgb_bytes = 0u;
  if (!checked_mul_size(size_t(width), size_t(height), total_pix) ||
      total_pix > 67108864u ||
      !checked_mul_size(total_pix, 3u, rgb_elems) ||
      !checked_mul_size(rgb_elems, sizeof(float), rgb_bytes))
  {
    return -1;
  }

  try {
  /* Snapshot candidate buffers if input and output ranges overlap (prevents parallel in-place race). */
  std::vector<float> snap_rgb;
  const float *src_rgb = cand_rgb;
  const uintptr_t cr_beg = reinterpret_cast<uintptr_t>(cand_rgb);
  const uintptr_t cr_end = cr_beg + rgb_bytes;
  const uintptr_t or_beg = reinterpret_cast<uintptr_t>(out_rgb);
  const uintptr_t or_end = or_beg + rgb_bytes;
  if (cr_beg < or_end && or_beg < cr_end) {
    snap_rgb.assign(cand_rgb, cand_rgb + rgb_elems);
    src_rgb = snap_rgb.data();
  }
  std::vector<float> snap_w;
  const float *src_weight = cand_weight;
  if (cand_weight && out_weight) {
    const size_t w_bytes = total_pix * sizeof(float);
    const uintptr_t cw_beg = reinterpret_cast<uintptr_t>(cand_weight);
    const uintptr_t cw_end = cw_beg + w_bytes;
    const uintptr_t ow_beg = reinterpret_cast<uintptr_t>(out_weight);
    const uintptr_t ow_end = ow_beg + w_bytes;
    if (cw_beg < ow_end && ow_beg < cw_end) {
      snap_w.assign(cand_weight, cand_weight + total_pix);
      src_weight = snap_w.data();
    }
  }

  const int32_t eff_rad = std::clamp<int32_t>(radius, 1, std::max(width, height));
  const int32_t eff_nbr = std::clamp<int32_t>(num_neighbors, 0, 64);

  auto lum = [](float r, float g, float b) -> float {
    return 0.2126f * std::max(r, 0.0f) + 0.7152f * std::max(g, 0.0f) + 0.0722f * std::max(b, 0.0f);
  };

  angelo_gpu_sim::parallel_for(
      height,
      [&](int32_t y_beg, int32_t y_end) {
        for (int32_t y = y_beg; y < y_end; ++y) {
          for (int32_t x = 0; x < width; ++x) {
            const size_t pid = size_t(y) * size_t(width) + size_t(x);
            const size_t b3 = pid * 3u;
            const float nlen2 = nrm_xyz[b3] * nrm_xyz[b3] + nrm_xyz[b3 + 1u] * nrm_xyz[b3 + 1u] +
                                nrm_xyz[b3 + 2u] * nrm_xyz[b3 + 2u];
            if (nlen2 < 1e-10f) {
              out_rgb[b3 + 0u] = 0.0f;
              out_rgb[b3 + 1u] = 0.0f;
              out_rgb[b3 + 2u] = 0.0f;
              if (out_weight) {
                out_weight[pid] = 0.0f;
              }
              continue;
            }

            float ni[3];
            norm3(nrm_xyz + b3, ni);
            const float pi[3] = {pos_xyz[b3], pos_xyz[b3 + 1u], pos_xyz[b3 + 2u]};

            /* Estimate local surface step from immediate valid 4-neighbors for scale-invariant depth test. */
            float local_step = 1e30f;
            const int32_t dxy[4][2] = {{-1, 0}, {1, 0}, {0, -1}, {0, 1}};
            for (int d = 0; d < 4; ++d) {
              const int32_t ax = x + dxy[d][0];
              const int32_t ay = y + dxy[d][1];
              if (ax < 0 || ax >= width || ay < 0 || ay >= height) {
                continue;
              }
              const size_t ab3 = (size_t(ay) * size_t(width) + size_t(ax)) * 3u;
              const float an2 = nrm_xyz[ab3] * nrm_xyz[ab3] + nrm_xyz[ab3 + 1u] * nrm_xyz[ab3 + 1u] +
                                nrm_xyz[ab3 + 2u] * nrm_xyz[ab3 + 2u];
              if (an2 < 1e-10f) {
                continue;
              }
              const float dx = pos_xyz[ab3] - pi[0];
              const float dy = pos_xyz[ab3 + 1u] - pi[1];
              const float dz = pos_xyz[ab3 + 2u] - pi[2];
              const float dist = std::sqrt(dx * dx + dy * dy + dz * dz);
              if (dist > 1e-6f && dist < local_step) {
                local_step = dist;
              }
            }
            if (local_step > 1e20f) {
              local_step = 0.1f;
            }
            const float max_spatial_dist = float(eff_rad) * local_step * 3.0f + 1e-3f;

            /* Initial reservoir with center pixel sample (tracks both MIS-accumulated radiance & W). */
            float y_rgb[3] = {
                std::max(src_rgb[b3 + 0u], 0.0f),
                std::max(src_rgb[b3 + 1u], 0.0f),
                std::max(src_rgb[b3 + 2u], 0.0f),
            };
            float p_hat_y = lum(y_rgb[0], y_rgb[1], y_rgb[2]);
            const float wi_in = src_weight ? std::max(src_weight[pid], 0.0f) : 1.0f;
            float w_sum = p_hat_y * wi_in;
            float acc_rgb[3] = {y_rgb[0] * wi_in, y_rgb[1] * wi_in, y_rgb[2] * wi_in};
            float acc_w = wi_in;
            int32_t M_valid = 1;

            for (int32_t k = 0; k < eff_nbr; ++k) {
              uint32_t rnd[4];
              philox4x32_10(uint32_t(x), uint32_t(y), uint32_t(k), 0x52455354u, seed, seed ^ 0x3C6EF372u, rnd);
              const double angle = 2.0 * double(kPi) * double(u32_to_unit_float(rnd[0]));
              const double r_off = std::sqrt(double(u32_to_unit_float(rnd[1]))) * double(eff_rad);
              const int64_t nx64 = int64_t(x) + std::llround(std::cos(angle) * r_off);
              const int64_t ny64 = int64_t(y) + std::llround(std::sin(angle) * r_off);
              const int32_t nx = int32_t(std::clamp<int64_t>(nx64, 0LL, int64_t(width - 1)));
              const int32_t ny = int32_t(std::clamp<int64_t>(ny64, 0LL, int64_t(height - 1)));
              if (nx == x && ny == y) {
                continue;
              }

              const size_t jid = size_t(ny) * size_t(width) + size_t(nx);
              const size_t jb3 = jid * 3u;
              const float nj_len2 = nrm_xyz[jb3] * nrm_xyz[jb3] + nrm_xyz[jb3 + 1u] * nrm_xyz[jb3 + 1u] +
                                    nrm_xyz[jb3 + 2u] * nrm_xyz[jb3 + 2u];
              if (nj_len2 < 1e-10f) {
                continue;
              }
              float nj[3];
              norm3(nrm_xyz + jb3, nj);
              const float ndot = ni[0] * nj[0] + ni[1] * nj[1] + ni[2] * nj[2];
              if (ndot < 0.85f) {
                continue;
              }

              const float dpx = pos_xyz[jb3 + 0u] - pi[0];
              const float dpy = pos_xyz[jb3 + 1u] - pi[1];
              const float dpz = pos_xyz[jb3 + 2u] - pi[2];
              const float dist = std::sqrt(dpx * dpx + dpy * dpy + dpz * dpz);
              const float plane_dist = std::fabs(dpx * ni[0] + dpy * ni[1] + dpz * ni[2]);
              if (dist > max_spatial_dist || plane_dist > std::max(0.35f * dist, 0.5f * local_step)) {
                continue;
              }

              const float q_rgb[3] = {
                  std::max(src_rgb[jb3 + 0u], 0.0f),
                  std::max(src_rgb[jb3 + 1u], 0.0f),
                  std::max(src_rgb[jb3 + 2u], 0.0f),
              };
              const float nd = clamp01(ndot);
              const float p_hat_q = lum(q_rgb[0], q_rgb[1], q_rgb[2]) * nd;
              const float wj_in = src_weight ? std::max(src_weight[jid], 0.0f) : 1.0f;
              const float w_cand = p_hat_q * wj_in;
              const float w_mis = wj_in * nd * nd * nd * nd;

              acc_rgb[0] += q_rgb[0] * w_mis;
              acc_rgb[1] += q_rgb[1] * w_mis;
              acc_rgb[2] += q_rgb[2] * w_mis;
              acc_w += w_mis;
              w_sum += w_cand;
              ++M_valid;
              if (w_sum > 0.0f && u32_to_unit_float(rnd[2]) * w_sum < w_cand) {
                y_rgb[0] = q_rgb[0];
                y_rgb[1] = q_rgb[1];
                y_rgb[2] = q_rgb[2];
                p_hat_y = p_hat_q;
              }
            }

            /* Unbiased multi-sample MIS radiance estimate + reservoir MIS weight W_out. */
            float W_out = 0.0f;
            if (p_hat_y > 1e-12f && M_valid > 0) {
              W_out = w_sum / (float(M_valid) * p_hat_y);
            }
            if (acc_w > 1e-12f) {
              const float inv_acc = 1.0f / acc_w;
              out_rgb[b3 + 0u] = acc_rgb[0] * inv_acc;
              out_rgb[b3 + 1u] = acc_rgb[1] * inv_acc;
              out_rgb[b3 + 2u] = acc_rgb[2] * inv_acc;
            }
            else {
              out_rgb[b3 + 0u] = y_rgb[0] * W_out;
              out_rgb[b3 + 1u] = y_rgb[1] * W_out;
              out_rgb[b3 + 2u] = y_rgb[2] * W_out;
            }
            if (out_weight) {
              out_weight[pid] = W_out;
            }
          }
        }
      },
      8);

  return ANGELO_GPUSIM_BACKEND_CPU;
  }
  catch (...) {
    return -99;
  }
}

/* ==================== JUPITER-03: GAUSSIAN HYBRID PROXY ==================== */

int32_t angelo_jupiter_mesh_to_surfels(const float *verts_xyz,
                                       int32_t num_verts,
                                       const int32_t *tris_ijk,
                                       int32_t num_tris,
                                       const float albedo[3],
                                       float roughness,
                                       float metallic,
                                       int32_t target_surfels,
                                       uint32_t seed,
                                       AngeloJupiterSurfel *out_surfels,
                                       int32_t max_surfels)
{
  if (!verts_xyz || !tris_ijk || !out_surfels || num_verts < 3 || num_tris < 1 ||
      target_surfels < 1 || max_surfels < 1)
  {
    return -1;
  }

  try {
  const int32_t count = std::min<int32_t>(target_surfels, max_surfels);
  const float alb[3] = {
      albedo ? clamp01(albedo[0]) : 0.7f,
      albedo ? clamp01(albedo[1]) : 0.7f,
      albedo ? clamp01(albedo[2]) : 0.7f,
  };
  const float rough = clampf(roughness, 0.04f, 0.99f);
  const float met = clamp01(metallic);

  struct ValidTri {
    int32_t i0, i1, i2;
    float nx, ny, nz;
    float aspect;
  };
  std::vector<ValidTri> vtris;
  std::vector<double> cdf;
  vtris.reserve(size_t(num_tris));
  cdf.reserve(size_t(num_tris));

  double total_area = 0.0;
  for (int32_t t = 0; t < num_tris; ++t) {
    const size_t tb = size_t(t) * 3u;
    const int32_t i0 = tris_ijk[tb + 0u];
    const int32_t i1 = tris_ijk[tb + 1u];
    const int32_t i2 = tris_ijk[tb + 2u];
    if (i0 < 0 || i0 >= num_verts || i1 < 0 || i1 >= num_verts || i2 < 0 || i2 >= num_verts) {
      continue;
    }
    const float *v0 = verts_xyz + size_t(i0) * 3u;
    const float *v1 = verts_xyz + size_t(i1) * 3u;
    const float *v2 = verts_xyz + size_t(i2) * 3u;
    const double e1x = double(v1[0]) - double(v0[0]);
    const double e1y = double(v1[1]) - double(v0[1]);
    const double e1z = double(v1[2]) - double(v0[2]);
    const double e2x = double(v2[0]) - double(v0[0]);
    const double e2y = double(v2[1]) - double(v0[1]);
    const double e2z = double(v2[2]) - double(v0[2]);
    const double cx = e1y * e2z - e1z * e2y;
    const double cy = e1z * e2x - e1x * e2z;
    const double cz = e1x * e2y - e1y * e2x;
    const double dbl_area = std::sqrt(cx * cx + cy * cy + cz * cz);
    if (std::isfinite(dbl_area) && dbl_area > 1e-12) {
      const double inv = 1.0 / dbl_area;
      const double l1 = std::sqrt(e1x * e1x + e1y * e1y + e1z * e1z);
      const double l2 = std::sqrt(e2x * e2x + e2y * e2y + e2z * e2z);
      const float asp = clampf(float(std::sqrt(std::max(l1, 1e-6) / std::max(l2, 1e-6))), 0.75f, 1.35f);
      total_area += 0.5 * dbl_area;
      vtris.push_back({i0, i1, i2, float(cx * inv), float(cy * inv), float(cz * inv), asp});
      cdf.push_back(total_area);
    }
  }

  if (vtris.empty() || total_area <= 1e-12) {
    return 0;
  }

  const int32_t num_valid = int32_t(vtris.size());
  const float surfel_area = float(total_area / double(count));
  const float r_base = std::sqrt(std::max(surfel_area, 1e-12f) / kPi) * 1.15f;

  angelo_gpu_sim::parallel_for(
      count,
      [&](int32_t s_beg, int32_t s_end) {
        for (int32_t s = s_beg; s < s_end; ++s) {
          uint32_t rnd[4];
          philox4x32_10(uint32_t(s), 0x53555246u, 0u, 0u, seed, seed ^ 0x6A09E667u, rnd);
          const double u_cdf = (double(s) + double(u32_to_unit_float(rnd[0]))) / double(count);
          const double target_a = u_cdf * total_area;

          auto it = std::lower_bound(cdf.begin(), cdf.end(), target_a);
          int32_t t = (it == cdf.end()) ? (num_valid - 1) : int32_t(it - cdf.begin());
          if (t < 0) {
            t = 0;
          }
          if (t >= num_valid) {
            t = num_valid - 1;
          }

          const ValidTri &vt = vtris[size_t(t)];
          const float u1 = u32_to_unit_float(rnd[1]);
          const float u2 = u32_to_unit_float(rnd[2]);
          const float su1 = std::sqrt(u1);
          const float b0 = 1.0f - su1;
          const float b1 = u2 * su1;
          const float b2 = 1.0f - b0 - b1;

          const float *v0 = verts_xyz + size_t(vt.i0) * 3u;
          const float *v1 = verts_xyz + size_t(vt.i1) * 3u;
          const float *v2 = verts_xyz + size_t(vt.i2) * 3u;

          AngeloJupiterSurfel out{};
          out.pos[0] = b0 * v0[0] + b1 * v1[0] + b2 * v2[0];
          out.pos[1] = b0 * v0[1] + b1 * v1[1] + b2 * v2[1];
          out.pos[2] = b0 * v0[2] + b1 * v1[2] + b2 * v2[2];
          out.normal[0] = vt.nx;
          out.normal[1] = vt.ny;
          out.normal[2] = vt.nz;
          const float asp = vt.aspect;
          out.scale[0] = r_base * asp;
          out.scale[1] = r_base / asp;
          out.albedo[0] = alb[0];
          out.albedo[1] = alb[1];
          out.albedo[2] = alb[2];
          out.roughness = rough;
          out.metallic = met;
          out.opacity = 1.0f;
          out.area = surfel_area;
          out.pad = 0.0f;
          out_surfels[s] = out;
        }
      },
      256);

  return count;
  }
  catch (...) {
    return -99;
  }
}

int32_t angelo_jupiter_splat_lod_cut(const AngeloJupiterSurfel *in_surfels,
                                     int32_t num_in,
                                     const float cam_pos[3],
                                     float pixel_error_threshold,
                                     int32_t target_budget,
                                     AngeloJupiterSurfel *out_surfels,
                                     int32_t max_out)
{
  if (!in_surfels || !out_surfels || num_in < 0 || max_out < 1 ||
      !std::isfinite(pixel_error_threshold))
  {
    return -1;
  }
  if (cam_pos && (!std::isfinite(cam_pos[0]) || !std::isfinite(cam_pos[1]) || !std::isfinite(cam_pos[2]))) {
    return -1;
  }
  if (num_in == 0) {
    return 0;
  }

  try {
  const int32_t budget = (target_budget > 0) ? std::min<int32_t>(target_budget, max_out) : max_out;
  if (num_in <= budget && pixel_error_threshold <= 0.0f) {
    std::memmove(out_surfels, in_surfels, size_t(num_in) * sizeof(AngeloJupiterSurfel));
    return num_in;
  }

  /* Filter non-finite input surfels so bounds, clustering & nth_element never hit UB. */
  std::vector<AngeloJupiterSurfel> cur;
  cur.reserve(size_t(num_in));
  for (int32_t i = 0; i < num_in; ++i) {
    const auto &s = in_surfels[i];
    if (std::isfinite(s.pos[0]) && std::isfinite(s.pos[1]) && std::isfinite(s.pos[2]) &&
        std::isfinite(s.normal[0]) && std::isfinite(s.normal[1]) && std::isfinite(s.normal[2]) &&
        std::isfinite(s.scale[0]) && std::isfinite(s.scale[1]) && std::isfinite(s.area) &&
        std::isfinite(s.opacity))
    {
      cur.push_back(s);
    }
  }
  if (cur.empty()) {
    return 0;
  }

  /* Compute scene bounding box and median camera distance. */
  float bmin[3] = {cur[0].pos[0], cur[0].pos[1], cur[0].pos[2]};
  float bmax[3] = {bmin[0], bmin[1], bmin[2]};
  double sum_scale = 0.0;
  double min_cam_dist = 1e30;
  for (const auto &s : cur) {
    for (int a = 0; a < 3; ++a) {
      bmin[a] = std::min(bmin[a], s.pos[a]);
      bmax[a] = std::max(bmax[a], s.pos[a]);
    }
    sum_scale += 0.5 * double(s.scale[0] + s.scale[1]);
    if (cam_pos) {
      const double dx = double(s.pos[0]) - double(cam_pos[0]);
      const double dy = double(s.pos[1]) - double(cam_pos[1]);
      const double dz = double(s.pos[2]) - double(cam_pos[2]);
      const double d = std::sqrt(dx * dx + dy * dy + dz * dz);
      if (std::isfinite(d) && d < min_cam_dist) {
        min_cam_dist = d;
      }
    }
  }
  const double ddx = double(bmax[0]) - double(bmin[0]);
  const double ddy = double(bmax[1]) - double(bmin[1]);
  const double ddz = double(bmax[2]) - double(bmin[2]);
  const float diag = std::max(float(std::sqrt(ddx * ddx + ddy * ddy + ddz * ddz)), 1e-4f);
  const float avg_scale = std::max(float(sum_scale / double(cur.size())), diag * 1e-4f);
  const float ref_dist = (cam_pos && min_cam_dist < 1e20) ? std::max(float(min_cam_dist), 0.1f) : 1.0f;

  struct ClusterAccum {
    double w_sum = 0.0;
    double area_sum = 0.0;
    double px = 0.0, py = 0.0, pz = 0.0;
    double p2 = 0.0;
    double nx = 0.0, ny = 0.0, nz = 0.0;
    double alb[3] = {0.0, 0.0, 0.0};
    double rough = 0.0;
    double met = 0.0;
    double aspect_sum = 0.0;
    double one_minus_op = 1.0;
    float fallback_n[3] = {0.0f, 0.0f, 1.0f};
  };

  std::vector<AngeloJupiterSurfel> next;

  float cell_size = std::max(avg_scale * 1.5f, diag * 0.002f);
  if (pixel_error_threshold > 0.0f && cam_pos) {
    cell_size = std::max(cell_size, ref_dist * pixel_error_threshold * 0.002f);
  }

  int32_t normal_mode = 2; /* 2 = 24 cones, 1 = 6 cube faces, 0 = isotropic */
  for (int iter = 0; iter < 24; ++iter) {
    if (int32_t(cur.size()) <= budget && (iter > 0 || pixel_error_threshold <= 0.0f)) {
      break;
    }

    std::unordered_map<uint64_t, ClusterAccum> clusters;
    clusters.reserve(cur.size());

    for (const auto &s : cur) {
      int32_t band = 0;
      float local_cell = cell_size;
      if (cam_pos && pixel_error_threshold > 0.0f) {
        const double dx = double(s.pos[0]) - double(cam_pos[0]);
        const double dy = double(s.pos[1]) - double(cam_pos[1]);
        const double dz = double(s.pos[2]) - double(cam_pos[2]);
        const double dist = std::sqrt(dx * dx + dy * dy + dz * dz);
        const double ratio = std::max(dist / double(ref_dist), 1.0);
        const double lg = std::isfinite(ratio) ? std::floor(std::log2(ratio)) : 6.0;
        band = int32_t(std::clamp(lg, 0.0, 6.0));
        local_cell = cell_size * float(1 << band);
      }

      const double inv_c = 1.0 / std::max(double(local_cell), 1e-6);
      auto clamp_cell = [&](double v) -> int32_t {
        if (!std::isfinite(v)) return 0;
        return int32_t(std::clamp(std::floor(v), -1e9, 1e9));
      };
      const int32_t ix = clamp_cell((double(s.pos[0]) - double(bmin[0])) * inv_c);
      const int32_t iy = clamp_cell((double(s.pos[1]) - double(bmin[1])) * inv_c);
      const int32_t iz = clamp_cell((double(s.pos[2]) - double(bmin[2])) * inv_c);
      const uint32_t nbin = quantize_normal_cone(s.normal, normal_mode);
      const uint64_t key = pack_lod_key(band, ix, iy, iz, nbin);

      auto &cl = clusters[key];
      const double w = std::max(double(s.area), 1e-10) * double(clampf(s.opacity, 0.01f, 1.0f));
      if (cl.w_sum == 0.0) {
        cl.fallback_n[0] = s.normal[0];
        cl.fallback_n[1] = s.normal[1];
        cl.fallback_n[2] = s.normal[2];
      }
      cl.w_sum += w;
      cl.area_sum += double(std::max(s.area, 0.0f));
      cl.px += w * double(s.pos[0]);
      cl.py += w * double(s.pos[1]);
      cl.pz += w * double(s.pos[2]);
      cl.p2 += w * (double(s.pos[0]) * double(s.pos[0]) + double(s.pos[1]) * double(s.pos[1]) +
                    double(s.pos[2]) * double(s.pos[2]));
      cl.nx += w * double(s.normal[0]);
      cl.ny += w * double(s.normal[1]);
      cl.nz += w * double(s.normal[2]);
      cl.alb[0] += w * double(s.albedo[0]);
      cl.alb[1] += w * double(s.albedo[1]);
      cl.alb[2] += w * double(s.albedo[2]);
      cl.rough += w * double(s.roughness);
      cl.met += w * double(s.metallic);
      const double asp = double(std::max(s.scale[0], 1e-5f)) / double(std::max(s.scale[1], 1e-5f));
      cl.aspect_sum += w * std::clamp(asp, 0.5, 2.0);
      cl.one_minus_op *= double(1.0f - clamp01(s.opacity));
    }

    next.clear();
    next.reserve(clusters.size());
    for (const auto &kv : clusters) {
      const ClusterAccum &cl = kv.second;
      if (cl.w_sum <= 0.0) {
        continue;
      }
      const double inv_w = 1.0 / cl.w_sum;
      AngeloJupiterSurfel m{};
      m.pos[0] = float(cl.px * inv_w);
      m.pos[1] = float(cl.py * inv_w);
      m.pos[2] = float(cl.pz * inv_w);

      const double nlen = std::sqrt(cl.nx * cl.nx + cl.ny * cl.ny + cl.nz * cl.nz);
      if (nlen > 1e-9) {
        m.normal[0] = float(cl.nx / nlen);
        m.normal[1] = float(cl.ny / nlen);
        m.normal[2] = float(cl.nz / nlen);
      }
      else {
        norm3(cl.fallback_n, m.normal);
      }

      m.albedo[0] = clamp01(float(cl.alb[0] * inv_w));
      m.albedo[1] = clamp01(float(cl.alb[1] * inv_w));
      m.albedo[2] = clamp01(float(cl.alb[2] * inv_w));
      m.roughness = clampf(float(cl.rough * inv_w), 0.04f, 0.99f);
      m.metallic = clamp01(float(cl.met * inv_w));
      m.opacity = clampf(float(1.0 - cl.one_minus_op), 0.05f, 1.0f);
      m.area = float(cl.area_sum);

      const double mean_p2 = double(m.pos[0]) * double(m.pos[0]) +
                             double(m.pos[1]) * double(m.pos[1]) +
                             double(m.pos[2]) * double(m.pos[2]);
      const double var_p = std::max(0.0, cl.p2 * inv_w - mean_p2);
      const float r_area = std::sqrt(std::max(m.area, 1e-12f) / kPi) * 1.15f;
      const float r_spread = float(std::sqrt(var_p));
      const float r_new = std::max(r_area, std::min(r_spread, r_area * 1.5f));
      const float asp = clampf(std::sqrt(float(cl.aspect_sum * inv_w)), 0.75f, 1.35f);
      m.scale[0] = r_new * asp;
      m.scale[1] = r_new / asp;
      m.pad = 0.0f;
      next.push_back(m);
    }

    const bool stalled = (next.size() >= cur.size());
    cur.swap(next);

    if (int32_t(cur.size()) <= budget) {
      break;
    }

    cell_size = stalled ? std::max(cell_size * 2.5f, diag * 0.02f) : (cell_size * 1.75f);
    if (cell_size > diag * 0.35f && normal_mode > 1) {
      normal_mode = 1;
    }
    if (cell_size > diag * 0.75f && normal_mode > 0) {
      normal_mode = 0;
    }
  }

  /* Guarantee output never exceeds budget (select highest-area surfels if still above budget). */
  if (int32_t(cur.size()) > budget) {
    std::nth_element(
        cur.begin(),
        cur.begin() + budget,
        cur.end(),
        [](const AngeloJupiterSurfel &a, const AngeloJupiterSurfel &b) { return a.area > b.area; });
    cur.resize(size_t(budget));
  }

  const int32_t out_count = int32_t(cur.size());
  std::memcpy(out_surfels, cur.data(), size_t(out_count) * sizeof(AngeloJupiterSurfel));
  return out_count;
  }
  catch (...) {
    return -99;
  }
}

int32_t angelo_jupiter_splat_render(const AngeloJupiterSurfel *surfels,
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
                                    float *out_depth,
                                    int32_t backend)
{
  if (!cam_pos || !cam_fwd || !cam_right || !cam_up || !light_dir || !light_rgb || !env_rgb ||
      !out_rgb || width <= 0 || height <= 0 || num_surfels < 0 ||
      !std::isfinite(tan_half_fov_x) || !(tan_half_fov_x > 0.0f) ||
      !std::isfinite(tan_half_fov_y) || !(tan_half_fov_y > 0.0f))
  {
    return -1;
  }
  for (int a = 0; a < 3; ++a) {
    if (!std::isfinite(cam_pos[a]) || !std::isfinite(cam_fwd[a]) ||
        !std::isfinite(cam_right[a]) || !std::isfinite(cam_up[a]) ||
        !std::isfinite(light_dir[a]) || !std::isfinite(light_rgb[a]) ||
        !std::isfinite(env_rgb[a]))
    {
      return -1;
    }
  }

  try {
  const int64_t total_pix = int64_t(width) * int64_t(height);
  if (total_pix <= 0 || total_pix > 67108864LL) {
    return -1;
  }

#ifdef __APPLE__
  const bool want_metal = (backend == ANGELO_GPUSIM_BACKEND_METAL) ||
                          (backend == ANGELO_GPUSIM_BACKEND_AUTO && total_pix >= 4096 && num_surfels > 0);
  if (want_metal && angelo_jupiter_metal_render_available()) {
    const int32_t rc = angelo_jupiter_metal_splat_render(surfels,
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
                                                         out_rgb,
                                                         out_depth);
    if (rc == ANGELO_GPUSIM_BACKEND_METAL) {
      return rc;
    }
  }
#endif

#ifdef ANGELO_GPUSIM_HAS_CUDA
  const bool want_cuda = (backend == ANGELO_GPUSIM_BACKEND_CUDA) ||
                         (backend == ANGELO_GPUSIM_BACKEND_AUTO && total_pix >= 32768 && num_surfels > 0);
  if (want_cuda && angelo_jupiter_cuda_render_available()) {
    const int32_t rc = angelo_jupiter_cuda_splat_render(surfels,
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
                                                        out_rgb,
                                                        out_depth);
    if (rc == ANGELO_GPUSIM_BACKEND_CUDA) {
      return rc;
    }
  }
#endif

  (void)backend;
  (void)total_pix;
  return cpu_splat_render(surfels,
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
                          out_rgb,
                          out_depth);
  }
  catch (...) {
    return -99;
  }
}

int32_t angelo_jupiter_surfels_to_sdf(const AngeloJupiterSurfel *surfels,
                                      int32_t num_surfels,
                                      const float bmin[3],
                                      const float bmax[3],
                                      int32_t nx,
                                      int32_t ny,
                                      int32_t nz,
                                      float *out_field,
                                      int32_t backend)
{
  (void)backend;
  if (!bmin || !bmax || !out_field || nx < 2 || ny < 2 || nz < 2 || num_surfels < 0) {
    return -1;
  }
  for (int a = 0; a < 3; ++a) {
    if (!std::isfinite(bmin[a]) || !std::isfinite(bmax[a])) {
      return -1;
    }
  }
  size_t nxy = 0u, total_vox = 0u, vox_bytes = 0u;
  if (!checked_mul_size(size_t(nx), size_t(ny), nxy) ||
      !checked_mul_size(nxy, size_t(nz), total_vox) ||
      total_vox > 134217728u ||
      !checked_mul_size(total_vox, sizeof(float), vox_bytes))
  {
    return -1;
  }
  (void)vox_bytes;

  try {
  if (num_surfels == 0 || !surfels) {
    std::fill(out_field, out_field + total_vox, 1e3f);
    return ANGELO_GPUSIM_BACKEND_CPU;
  }

  const float dx = (bmax[0] - bmin[0]) / float(nx - 1);
  const float dy = (bmax[1] - bmin[1]) / float(ny - 1);
  const float dz = (bmax[2] - bmin[2]) / float(nz - 1);
  const float h_vox = std::max(std::fabs(dx), std::max(std::fabs(dy), std::fabs(dz)));

  /* Pre-normalize surfel normals & compute characteristic surfel spacing (skip non-finite surfels). */
  struct SdfSurfel {
    float px, py, pz;
    float nx, ny, nz;
    float area;
    float inv_2sigma2;
  };
  std::vector<SdfSurfel> ss;
  ss.reserve(size_t(num_surfels));
  float smin[3] = {0.0f, 0.0f, 0.0f};
  float smax[3] = {0.0f, 0.0f, 0.0f};
  double sum_scale = 0.0;

  for (int32_t i = 0; i < num_surfels; ++i) {
    const AngeloJupiterSurfel &in = surfels[i];
    if (!std::isfinite(in.pos[0]) || !std::isfinite(in.pos[1]) || !std::isfinite(in.pos[2]) ||
        !std::isfinite(in.normal[0]) || !std::isfinite(in.normal[1]) || !std::isfinite(in.normal[2]) ||
        !std::isfinite(in.scale[0]) || !std::isfinite(in.scale[1]) || !std::isfinite(in.area))
    {
      continue;
    }
    float n[3];
    norm3(in.normal, n);
    const float sc = 0.5f * (std::max(in.scale[0], 1e-5f) + std::max(in.scale[1], 1e-5f));
    const float sigma = std::max(1.35f * sc, 1.35f * h_vox);
    if (ss.empty()) {
      for (int a = 0; a < 3; ++a) {
        smin[a] = smax[a] = in.pos[a];
      }
    }
    else {
      for (int a = 0; a < 3; ++a) {
        smin[a] = std::min(smin[a], in.pos[a]);
        smax[a] = std::max(smax[a], in.pos[a]);
      }
    }
    ss.push_back({
        in.pos[0],
        in.pos[1],
        in.pos[2],
        n[0],
        n[1],
        n[2],
        std::max(in.area, 1e-8f),
        0.5f / (sigma * sigma),
    });
    sum_scale += double(sc);
  }
  if (ss.empty()) {
    std::fill(out_field, out_field + total_vox, 1e3f);
    return ANGELO_GPUSIM_BACKEND_CPU;
  }
  const int32_t n_valid_s = int32_t(ss.size());

  const float avg_scale = float(sum_scale / double(n_valid_s));
  const float base_sigma = std::max(1.35f * avg_scale, 1.35f * h_vox);
  const float support_r = 3.0f * base_sigma;

  /* Build bounded uniform 3D spatial grid over surfel bounds (double-checked before int cast). */
  double g_min[3], g_max[3];
  for (int a = 0; a < 3; ++a) {
    g_min[a] = double(smin[a]) - double(support_r);
    g_max[a] = double(smax[a]) + double(support_r);
  }
  const double cell_sz = std::max(double(support_r), 1e-4);
  const int32_t gx = int32_t(std::clamp(std::ceil((g_max[0] - g_min[0]) / cell_sz), 1.0, 48.0));
  const int32_t gy = int32_t(std::clamp(std::ceil((g_max[1] - g_min[1]) / cell_sz), 1.0, 48.0));
  const int32_t gz = int32_t(std::clamp(std::ceil((g_max[2] - g_min[2]) / cell_sz), 1.0, 48.0));
  const double inv_cx = double(gx) / std::max(g_max[0] - g_min[0], 1e-6);
  const double inv_cy = double(gy) / std::max(g_max[1] - g_min[1], 1e-6);
  const double inv_cz = double(gz) / std::max(g_max[2] - g_min[2], 1e-6);
  const int32_t num_cells = gx * gy * gz;

  std::vector<int32_t> cell_counts(size_t(num_cells), 0);
  std::vector<int32_t> surfel_cell(size_t(n_valid_s), 0);
  for (int32_t i = 0; i < n_valid_s; ++i) {
    const int32_t cx = int32_t(std::clamp(std::floor((double(ss[size_t(i)].px) - g_min[0]) * inv_cx), 0.0, double(gx - 1)));
    const int32_t cy = int32_t(std::clamp(std::floor((double(ss[size_t(i)].py) - g_min[1]) * inv_cy), 0.0, double(gy - 1)));
    const int32_t cz = int32_t(std::clamp(std::floor((double(ss[size_t(i)].pz) - g_min[2]) * inv_cz), 0.0, double(gz - 1)));
    const int32_t cid = (cz * gy + cy) * gx + cx;
    surfel_cell[size_t(i)] = cid;
    cell_counts[size_t(cid)] += 1;
  }

  std::vector<int32_t> cell_offsets(size_t(num_cells + 1), 0);
  int32_t running = 0;
  for (int32_t c = 0; c < num_cells; ++c) {
    cell_offsets[size_t(c)] = running;
    running += cell_counts[size_t(c)];
  }
  cell_offsets[size_t(num_cells)] = running;

  std::vector<int32_t> cell_items(static_cast<size_t>(n_valid_s));
  std::vector<int32_t> cursor(cell_offsets.begin(), cell_offsets.begin() + num_cells);
  for (int32_t i = 0; i < n_valid_s; ++i) {
    const int32_t cid = surfel_cell[size_t(i)];
    cell_items[size_t(cursor[size_t(cid)]++)] = i;
  }

  /* Coarse occupied-cell centroids (<= 512) for fast exact-sign far-field distance. */
  struct CoarseNode {
    float px, py, pz;
    float nx, ny, nz;
  };
  std::vector<CoarseNode> coarse;
  coarse.reserve(512);
  std::vector<int32_t> non_empty_cells;
  non_empty_cells.reserve(size_t(num_cells));
  for (int32_t c = 0; c < num_cells; ++c) {
    if (cell_counts[size_t(c)] > 0) {
      non_empty_cells.push_back(c);
    }
  }
  const size_t stride_c = std::max<size_t>(1u, (non_empty_cells.size() + 511u) / 512u);
  for (size_t k = 0; k < non_empty_cells.size(); k += stride_c) {
    const int32_t cid = non_empty_cells[k];
    const int32_t beg = cell_offsets[size_t(cid)];
    const int32_t end = cell_offsets[size_t(cid + 1)];
    double wsum = 0.0, px = 0.0, py = 0.0, pz = 0.0, nx_a = 0.0, ny_a = 0.0, nz_a = 0.0;
    for (int32_t idx = beg; idx < end; ++idx) {
      const SdfSurfel &s = ss[size_t(cell_items[size_t(idx)])];
      const double w = double(s.area);
      wsum += w;
      px += w * double(s.px);
      py += w * double(s.py);
      pz += w * double(s.pz);
      nx_a += w * double(s.nx);
      ny_a += w * double(s.ny);
      nz_a += w * double(s.nz);
    }
    if (wsum > 0.0) {
      float cn[3] = {float(nx_a), float(ny_a), float(nz_a)};
      if (cn[0] * cn[0] + cn[1] * cn[1] + cn[2] * cn[2] <= 1e-12f) {
        const SdfSurfel &first = ss[size_t(cell_items[size_t(beg)])];
        cn[0] = first.nx;
        cn[1] = first.ny;
        cn[2] = first.nz;
      }
      else {
        norm3(cn, cn);
      }
      coarse.push_back({float(px / wsum), float(py / wsum), float(pz / wsum), cn[0], cn[1], cn[2]});
    }
  }

  const float support_r2 = support_r * support_r;

  angelo_gpu_sim::parallel_for(
      nz,
      [&](int32_t z_beg, int32_t z_end) {
        for (int32_t iz = z_beg; iz < z_end; ++iz) {
          const float pz = bmin[2] + float(iz) * dz;
          const double cz_d = std::floor((double(pz) - g_min[2]) * inv_cz);
          const bool z_in = std::isfinite(cz_d) && cz_d >= -1.0 && cz_d <= double(gz);
          const int32_t cz = z_in ? int32_t(cz_d) : -10;
          for (int32_t iy = 0; iy < ny; ++iy) {
            const float py = bmin[1] + float(iy) * dy;
            const double cy_d = std::floor((double(py) - g_min[1]) * inv_cy);
            const bool y_in = z_in && std::isfinite(cy_d) && cy_d >= -1.0 && cy_d <= double(gy);
            const int32_t cy = y_in ? int32_t(cy_d) : -10;
            const size_t row_off = (size_t(iz) * size_t(ny) + size_t(iy)) * size_t(nx);

            for (int32_t ix = 0; ix < nx; ++ix) {
              const float px = bmin[0] + float(ix) * dx;
              const double cx_d = std::floor((double(px) - g_min[0]) * inv_cx);
              const bool in_grid = y_in && std::isfinite(cx_d) && cx_d >= -1.0 && cx_d <= double(gx);
              const int32_t cx = in_grid ? int32_t(cx_d) : -10;

              float sum_wd = 0.0f;
              float sum_w = 0.0f;
              float min_d2 = 1e30f;

              if (in_grid) {
                const int32_t z0 = std::max<int32_t>(0, cz - 1);
                const int32_t z1 = std::min<int32_t>(gz - 1, cz + 1);
                const int32_t y0 = std::max<int32_t>(0, cy - 1);
                const int32_t y1 = std::min<int32_t>(gy - 1, cy + 1);
                const int32_t x0 = std::max<int32_t>(0, cx - 1);
                const int32_t x1 = std::min<int32_t>(gx - 1, cx + 1);

                for (int32_t kz = z0; kz <= z1; ++kz) {
                  for (int32_t ky = y0; ky <= y1; ++ky) {
                    const int32_t base_c = (kz * gy + ky) * gx;
                    for (int32_t kx = x0; kx <= x1; ++kx) {
                      const int32_t cid = base_c + kx;
                      const int32_t beg = cell_offsets[size_t(cid)];
                      const int32_t end = cell_offsets[size_t(cid + 1)];
                      for (int32_t idx = beg; idx < end; ++idx) {
                        const SdfSurfel &s = ss[size_t(cell_items[size_t(idx)])];
                        const float vx = px - s.px;
                        const float vy = py - s.py;
                        const float vz = pz - s.pz;
                        const float d2 = vx * vx + vy * vy + vz * vz;
                        if (d2 < min_d2) {
                          min_d2 = d2;
                        }
                        if (d2 <= support_r2) {
                          const float w = s.area * std::exp(-d2 * s.inv_2sigma2);
                          const float plane_d = vx * s.nx + vy * s.ny + vz * s.nz;
                          sum_wd += w * plane_d;
                          sum_w += w;
                        }
                      }
                    }
                  }
                }
              }

              float sdf_val = 0.0f;
              if (sum_w > 1e-12f) {
                const float d_mls = sum_wd / sum_w;
                const float min_dist = std::sqrt(min_d2);
                const float blend = clamp01((min_dist - 1.5f * base_sigma) / (1.5f * base_sigma));
                const float d_euclid = (d_mls >= 0.0f) ? min_dist : -min_dist;
                sdf_val = d_mls * (1.0f - blend) + d_euclid * blend;
              }
              else {
                /* Far field: nearest coarse cell centroid gives exact interior/exterior sign & distance. */
                float best_d2 = 1e30f;
                float best_dot = 1.0f;
                for (const auto &c : coarse) {
                  const float vx = px - c.px;
                  const float vy = py - c.py;
                  const float vz = pz - c.pz;
                  const float d2 = vx * vx + vy * vy + vz * vz;
                  if (d2 < best_d2) {
                    best_d2 = d2;
                    best_dot = vx * c.nx + vy * c.ny + vz * c.nz;
                  }
                }
                const float dist = std::sqrt(best_d2);
                sdf_val = (best_dot >= 0.0f) ? dist : -dist;
              }

              out_field[row_off + size_t(ix)] = std::isfinite(sdf_val) ? sdf_val : 1e3f;
            }
          }
        }
      },
      1);

  return ANGELO_GPUSIM_BACKEND_CPU;
  }
  catch (...) {
    return -99;
  }
}

}  // extern "C"
