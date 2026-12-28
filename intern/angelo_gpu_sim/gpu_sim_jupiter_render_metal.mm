/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * Apple Silicon Metal compute runners for Angelo v4.0.0 Jupitershot Render Silicon
 * (JUPITER-01 PHOTON-ADJOINT, JUPITER-02 NEURAL-RADIANCE-CACHE, JUPITER-03 GAUSSIAN-HYBRID-PROXY).
 */

#ifdef __APPLE__

#import <Foundation/Foundation.h>
#import <Metal/Metal.h>

#define ANGELO_JUPITER_RENDER_INTERNAL
#include "angelo_jupiter_render_api.h"
#include "gpu_sim_jupiter_render_metal_shaders.h"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <mutex>
#include <vector>

namespace {

constexpr float kJupPi = 3.14159265358979323846f;
constexpr float kJupInvPi = 0.31830988618379067154f;

struct JupiterAdjointParamsHost {
  float p[16];
  int32_t num_pixels;
  int32_t has_mask;
  int32_t has_target;
  int32_t write_rgb;
};

struct JupiterNrcParamsHost {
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

struct JupiterProjSurfelHost {
  float px, py, z;
  float conic_xx, conic_xy, conic_yy;
  float r, g, b;
  float opacity;
  float pad0, pad1;
};

struct JupiterSplatParamsHost {
  int32_t width;
  int32_t height;
  int32_t tiles_x;
  int32_t tiles_y;
  int32_t write_depth;
};

static_assert(sizeof(JupiterProjSurfelHost) == 48, "JupiterProjSurfelHost layout mismatch");

struct JupiterMetalState {
  id<MTLDevice> dev = nil;
  id<MTLCommandQueue> queue = nil;
  id<MTLComputePipelineState> pso_adjoint = nil;
  id<MTLComputePipelineState> pso_nrc = nil;
  id<MTLComputePipelineState> pso_splat = nil;
  bool ready = false;
  std::mutex mtx;

  struct PoolEntry {
    id<MTLBuffer> buf = nil;
    size_t capacity = 0;
  };
  std::vector<PoolEntry> pool;
  size_t pool_bytes = 0;
  static constexpr size_t kMaxPoolBytes = 256ULL * 1024ULL * 1024ULL;
};

static id<MTLDevice> jupiter_probe_device()
{
  static id<MTLDevice> dev = nil;
  static std::once_flag once;
  std::call_once(once, []() {
    @autoreleasepool {
      dev = MTLCreateSystemDefaultDevice();
    }
  });
  return dev;
}

static JupiterMetalState &jupiter_get_state()
{
  static JupiterMetalState st;
  static std::once_flag once;
  std::call_once(once, []() {
    @autoreleasepool {
      st.dev = jupiter_probe_device();
      if (!st.dev) {
        return;
      }
      st.queue = [st.dev newCommandQueue];
      if (!st.queue) {
        return;
      }
      NSError *err = nil;
      NSString *src = [NSString stringWithUTF8String:kAngeloJupiterRenderMSL];
      id<MTLLibrary> lib = [st.dev newLibraryWithSource:src options:nil error:&err];
      (void)err;
      if (!lib) {
        return;
      }
      auto mk = [&](const char *fn) -> id<MTLComputePipelineState> {
        id<MTLFunction> f = [lib newFunctionWithName:[NSString stringWithUTF8String:fn]];
        if (!f) {
          return nil;
        }
        NSError *pe = nil;
        id<MTLComputePipelineState> pso = [st.dev newComputePipelineStateWithFunction:f error:&pe];
        (void)pe;
        return pso;
      };
      st.pso_adjoint = mk("k_jupiter_photon_adjoint_eval");
      st.pso_nrc = mk("k_jupiter_nrc_query");
      st.pso_splat = mk("k_jupiter_splat_render");
      st.ready = (st.pso_adjoint != nil && st.pso_nrc != nil && st.pso_splat != nil);
    }
  });
  return st;
}

static size_t jupiter_align_pool_size(size_t bytes)
{
  const size_t sz = std::max<size_t>(bytes, 256u);
  if (sz > (4ULL * 1024ULL * 1024ULL)) {
    return (sz + 4095ULL) & ~4095ULL;
  }
  size_t p = 256u;
  while (p < sz && p < (1ULL << 30)) {
    p <<= 1;
  }
  return p;
}

static id<MTLBuffer> jupiter_pool_acquire(JupiterMetalState &st, size_t bytes)
{
  const size_t req = jupiter_align_pool_size(bytes);
  while (true) {
    size_t best_idx = SIZE_MAX;
    size_t best_cap = SIZE_MAX;
    for (size_t i = 0; i < st.pool.size(); ++i) {
      const auto &e = st.pool[i];
      if (e.capacity >= req && e.capacity <= req * 2 && e.capacity < best_cap) {
        best_cap = e.capacity;
        best_idx = i;
      }
    }
    if (best_idx == SIZE_MAX) {
      break;
    }
    id<MTLBuffer> b = st.pool[best_idx].buf;
    st.pool_bytes -= st.pool[best_idx].capacity;
    st.pool[best_idx] = st.pool.back();
    st.pool.pop_back();
    if ([b setPurgeableState:MTLPurgeableStateNonVolatile] != MTLPurgeableStateEmpty) {
      return b;
    }
  }
  return [st.dev newBufferWithLength:req options:MTLResourceStorageModeShared];
}

static void jupiter_pool_release(JupiterMetalState &st, id<MTLBuffer> b)
{
  if (!b) {
    return;
  }
  const size_t cap = size_t([b length]);
  if (cap > JupiterMetalState::kMaxPoolBytes / 2) {
    return;
  }
  [b setPurgeableState:MTLPurgeableStateVolatile];
  while (!st.pool.empty() && st.pool_bytes + cap > JupiterMetalState::kMaxPoolBytes) {
    st.pool_bytes -= st.pool.front().capacity;
    st.pool.erase(st.pool.begin());
  }
  try {
    st.pool.push_back({b, cap});
    st.pool_bytes += cap;
  }
  catch (...) {
    /* Discard buffer rather than terminating inside noexcept destructor on host OOM. */
  }
}

struct JupiterScopedBuf {
  JupiterMetalState &st;
  id<MTLBuffer> buf = nil;

  JupiterScopedBuf(JupiterMetalState &s, size_t bytes) : st(s), buf(jupiter_pool_acquire(s, bytes))
  {
  }
  ~JupiterScopedBuf()
  {
    jupiter_pool_release(st, buf);
  }
  JupiterScopedBuf(const JupiterScopedBuf &) = delete;
  JupiterScopedBuf &operator=(const JupiterScopedBuf &) = delete;
};

static inline float jup_clampf(float v, float lo, float hi)
{
  return v < lo ? lo : (v > hi ? hi : v);
}

static inline void jup_norm3(const float in[3], float out[3])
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

static inline void jup_shade_surfel_pbr(const AngeloJupiterSurfel &s,
                                        const float cam_pos[3],
                                        const float L[3],
                                        const float light_rgb[3],
                                        const float env_rgb[3],
                                        float out_rgb[3])
{
  float N[3];
  jup_norm3(s.normal, N);
  float v_raw[3] = {cam_pos[0] - s.pos[0], cam_pos[1] - s.pos[1], cam_pos[2] - s.pos[2]};
  float V[3];
  jup_norm3(v_raw, V);

  const float r = jup_clampf(s.roughness, 0.04f, 0.99f);
  const float met = jup_clampf(s.metallic, 0.0f, 1.0f);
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
    jup_norm3(H_raw, H);
    const float NdotH = std::max(N[0] * H[0] + N[1] * H[1] + N[2] * H[2], 0.0f);
    const float VdotH = jup_clampf(V[0] * H[0] + V[1] * H[1] + V[2] * H[2], 0.0f, 1.0f);
    const float alpha = r * r;
    const float alpha2 = alpha * alpha;
    const float denom_d = NdotH * NdotH * (alpha2 - 1.0f) + 1.0f;
    const float D = alpha2 / (kJupPi * denom_d * denom_d);
    const float k_ggx = 0.125f * (r + 1.0f) * (r + 1.0f);
    const float G_V = NdotV / (NdotV * (1.0f - k_ggx) + k_ggx);
    const float G_L = NdotL / (NdotL * (1.0f - k_ggx) + k_ggx);
    const float spec_scalar = (D * G_V * G_L) / (4.0f * NdotV);
    const float omv = 1.0f - VdotH;
    const float omv2 = omv * omv;
    const float omv5 = omv2 * omv2 * omv;
    const float nl_pi = NdotL * kJupInvPi;
    for (int c = 0; c < 3; ++c) {
      const float F = F0[c] + (1.0f - F0[c]) * omv5;
      const float spec = spec_scalar * F;
      const float diff = (1.0f - F) * (1.0f - met) * s.albedo[c] * nl_pi;
      out_rgb[c] += (diff + spec) * light_rgb[c];
    }
  }
}

struct ProjectedSortItem {
  JupiterProjSurfelHost s;
  int32_t min_tx;
  int32_t max_tx;
  int32_t min_ty;
  int32_t max_ty;
  int32_t orig_idx;
};

static bool jup_project_and_bin_surfels(const AngeloJupiterSurfel *surfels,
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
                                        std::vector<JupiterProjSurfelHost> &out_proj,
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
  jup_norm3(cam_fwd_in, cam_fwd);
  jup_norm3(cam_right_in, cam_right);
  jup_norm3(cam_up_in, cam_up);
  jup_norm3(light_dir_in, L);

  const float thx = std::max(tan_half_fov_x, 1e-4f);
  const float thy = std::max(tan_half_fov_y, 1e-4f);
  const float fx = 0.5f * float(width) / thx;
  const float fy = 0.5f * float(height) / thy;

  std::vector<ProjectedSortItem> items;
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
    jup_norm3(s.normal, N);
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

    ProjectedSortItem it{};
    it.s.px = px;
    it.s.py = py;
    it.s.z = z;
    it.s.conic_xx = float(cov_yy * inv_det);
    it.s.conic_xy = float(-cov_xy * inv_det);
    it.s.conic_yy = float(cov_xx * inv_det);
    float rgb[3];
    jup_shade_surfel_pbr(s, cam_pos, L, light_rgb, env_rgb, rgb);
    it.s.r = std::isfinite(rgb[0]) ? rgb[0] : 0.0f;
    it.s.g = std::isfinite(rgb[1]) ? rgb[1] : 0.0f;
    it.s.b = std::isfinite(rgb[2]) ? rgb[2] : 0.0f;
    it.s.opacity = jup_clampf(s.opacity, 0.0f, 1.0f);
    it.s.pad0 = 0.0f;
    it.s.pad1 = 0.0f;
    it.min_tx = std::max<int32_t>(0, min_x >> 4);
    it.max_tx = std::min<int32_t>(tiles_x - 1, max_x >> 4);
    it.min_ty = std::max<int32_t>(0, min_y >> 4);
    it.max_ty = std::min<int32_t>(tiles_y - 1, max_y >> 4);
    it.orig_idx = i;
    items.push_back(it);
  }

  std::sort(items.begin(), items.end(), [](const ProjectedSortItem &a, const ProjectedSortItem &b) {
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

int32_t angelo_jupiter_metal_render_available(void)
{
  @autoreleasepool {
    JupiterMetalState &st = jupiter_get_state();
    return st.ready ? 1 : 0;
  }
}

int32_t angelo_jupiter_metal_photon_adjoint_eval(const float *gbuf_pos_xyz,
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
  JupiterMetalState &st = jupiter_get_state();
  if (!st.ready) {
    return -20;
  }
  if (!gbuf_pos_xyz || !gbuf_nrm_xyz || !gbuf_view_xyz || !params || num_pixels <= 0) {
    return -1;
  }

  std::lock_guard<std::mutex> lk(st.mtx);
  @autoreleasepool {
    const size_t n_pix = size_t(num_pixels);
    const size_t vec3_bytes = n_pix * 3u * sizeof(float);
    const size_t mask_bytes = (gbuf_mask != nullptr) ? (n_pix * sizeof(float)) : 64u;
    const size_t tgt_bytes = (target_rgb != nullptr) ? vec3_bytes : 64u;
    const size_t out_rgb_bytes = (out_rendered_rgb != nullptr) ? vec3_bytes : 64u;

    const uint32_t tg_size = 128u;
    const uint32_t num_groups = std::min<uint32_t>((uint32_t(num_pixels) + tg_size - 1u) / tg_size, 1024u);
    const size_t part_bytes = size_t(num_groups) * 18u * sizeof(float);

    JupiterScopedBuf b_pos(st, 64u);
    JupiterScopedBuf b_nrm(st, vec3_bytes);
    JupiterScopedBuf b_view(st, vec3_bytes);
    JupiterScopedBuf b_mask(st, mask_bytes);
    JupiterScopedBuf b_tgt(st, tgt_bytes);
    JupiterScopedBuf b_out(st, out_rgb_bytes);
    JupiterScopedBuf b_part(st, part_bytes);

    if (!b_pos.buf || !b_nrm.buf || !b_view.buf || !b_mask.buf || !b_tgt.buf || !b_out.buf || !b_part.buf) {
      return -21;
    }

    std::memcpy([b_nrm.buf contents], gbuf_nrm_xyz, vec3_bytes);
    std::memcpy([b_view.buf contents], gbuf_view_xyz, vec3_bytes);
    if (gbuf_mask) {
      std::memcpy([b_mask.buf contents], gbuf_mask, n_pix * sizeof(float));
    }
    if (target_rgb) {
      std::memcpy([b_tgt.buf contents], target_rgb, vec3_bytes);
    }

    JupiterAdjointParamsHost P{};
    std::memcpy(P.p, params, 16u * sizeof(float));
    P.num_pixels = num_pixels;
    P.has_mask = (gbuf_mask != nullptr) ? 1 : 0;
    P.has_target = (target_rgb != nullptr) ? 1 : 0;
    P.write_rgb = (out_rendered_rgb != nullptr) ? 1 : 0;

    id<MTLCommandBuffer> cmd = [st.queue commandBuffer];
    id<MTLComputeCommandEncoder> enc = [cmd computeCommandEncoder];
    if (!cmd || !enc) {
      return -22;
    }

    [enc setComputePipelineState:st.pso_adjoint];
    [enc setBuffer:b_pos.buf offset:0 atIndex:0];
    [enc setBuffer:b_nrm.buf offset:0 atIndex:1];
    [enc setBuffer:b_view.buf offset:0 atIndex:2];
    [enc setBuffer:b_mask.buf offset:0 atIndex:3];
    [enc setBuffer:b_tgt.buf offset:0 atIndex:4];
    [enc setBuffer:b_out.buf offset:0 atIndex:5];
    [enc setBuffer:b_part.buf offset:0 atIndex:6];
    [enc setBytes:&P length:sizeof(P) atIndex:7];
    [enc dispatchThreadgroups:MTLSizeMake(num_groups, 1, 1)
        threadsPerThreadgroup:MTLSizeMake(tg_size, 1, 1)];
    [enc endEncoding];
    [cmd commit];
    [cmd waitUntilCompleted];

    if ([cmd status] != MTLCommandBufferStatusCompleted) {
      return -23;
    }

    if (out_rendered_rgb) {
      std::memcpy(out_rendered_rgb, [b_out.buf contents], vec3_bytes);
    }

    if (target_rgb != nullptr) {
      const float *parts = static_cast<const float *>([b_part.buf contents]);
      double sum[18];
      for (int j = 0; j < 18; ++j) {
        sum[j] = 0.0;
      }
      for (uint32_t g = 0; g < num_groups; ++g) {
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
    else {
      if (out_loss) {
        *out_loss = 0.0f;
      }
      if (out_grads) {
        std::memset(out_grads, 0, 16u * sizeof(float));
      }
    }

    return ANGELO_GPUSIM_BACKEND_METAL;
  }
}

int32_t angelo_jupiter_metal_nrc_query(const float *hash_table,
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
  JupiterMetalState &st = jupiter_get_state();
  if (!st.ready) {
    return -20;
  }
  if (!hash_table || !bmin || !inv_extent || !w0 || !b0 || !w1 || !b1 || !w2 || !b2 || !pos_xyz ||
      !dir_xyz || !nrm_xyz || !out_rgb || num_queries <= 0 || num_levels < 2 || num_levels > 8 ||
      hashmap_size < 256 || hashmap_size > 65536 || (hashmap_size & (hashmap_size - 1)) != 0 ||
      (hidden_dim != 16 && hidden_dim != 32))
  {
    return -1;
  }

  std::lock_guard<std::mutex> lk(st.mtx);
  @autoreleasepool {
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

    JupiterScopedBuf b_hash(st, hash_bytes);
    JupiterScopedBuf b_w(st, w_bytes);
    JupiterScopedBuf b_pos(st, q_bytes);
    JupiterScopedBuf b_dir(st, q_bytes);
    JupiterScopedBuf b_nrm(st, q_bytes);
    JupiterScopedBuf b_out(st, q_bytes);

    if (!b_hash.buf || !b_w.buf || !b_pos.buf || !b_dir.buf || !b_nrm.buf || !b_out.buf) {
      return -21;
    }

    std::memcpy([b_hash.buf contents], hash_table, hash_bytes);
    float *w_dst = static_cast<float *>([b_w.buf contents]);
    int32_t off = 0;
    std::memcpy(w_dst + off, w0, size_t(sz_w0) * sizeof(float));
    off += sz_w0;
    const int32_t off_b0 = off;
    std::memcpy(w_dst + off, b0, size_t(sz_b0) * sizeof(float));
    off += sz_b0;
    const int32_t off_w1 = off;
    std::memcpy(w_dst + off, w1, size_t(sz_w1) * sizeof(float));
    off += sz_w1;
    const int32_t off_b1 = off;
    std::memcpy(w_dst + off, b1, size_t(sz_b1) * sizeof(float));
    off += sz_b1;
    const int32_t off_w2 = off;
    std::memcpy(w_dst + off, w2, size_t(sz_w2) * sizeof(float));
    off += sz_w2;
    const int32_t off_b2 = off;
    std::memcpy(w_dst + off, b2, size_t(sz_b2) * sizeof(float));

    std::memcpy([b_pos.buf contents], pos_xyz, q_bytes);
    std::memcpy([b_dir.buf contents], dir_xyz, q_bytes);
    std::memcpy([b_nrm.buf contents], nrm_xyz, q_bytes);

    JupiterNrcParamsHost P{};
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

    id<MTLCommandBuffer> cmd = [st.queue commandBuffer];
    id<MTLComputeCommandEncoder> enc = [cmd computeCommandEncoder];
    if (!cmd || !enc) {
      return -22;
    }

    [enc setComputePipelineState:st.pso_nrc];
    [enc setBuffer:b_hash.buf offset:0 atIndex:0];
    [enc setBuffer:b_w.buf offset:0 atIndex:1];
    [enc setBuffer:b_pos.buf offset:0 atIndex:2];
    [enc setBuffer:b_dir.buf offset:0 atIndex:3];
    [enc setBuffer:b_nrm.buf offset:0 atIndex:4];
    [enc setBuffer:b_out.buf offset:0 atIndex:5];
    [enc setBytes:&P length:sizeof(P) atIndex:6];
    [enc dispatchThreads:MTLSizeMake(NSUInteger(num_queries), 1, 1)
        threadsPerThreadgroup:MTLSizeMake(128, 1, 1)];
    [enc endEncoding];
    [cmd commit];
    [cmd waitUntilCompleted];

    if ([cmd status] != MTLCommandBufferStatusCompleted) {
      return -23;
    }
    std::memcpy(out_rgb, [b_out.buf contents], q_bytes);
    return ANGELO_GPUSIM_BACKEND_METAL;
  }
}

int32_t angelo_jupiter_metal_splat_render(const AngeloJupiterSurfel *surfels,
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
  JupiterMetalState &st = jupiter_get_state();
  if (!st.ready) {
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
    return ANGELO_GPUSIM_BACKEND_METAL;
  }

  std::vector<JupiterProjSurfelHost> proj;
  std::vector<int32_t> tile_offsets;
  std::vector<int32_t> tile_indices;
  try {
    if (!jup_project_and_bin_surfels(surfels,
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
    return ANGELO_GPUSIM_BACKEND_METAL;
  }

  std::lock_guard<std::mutex> lk(st.mtx);
  @autoreleasepool {
    const size_t proj_bytes = proj.size() * sizeof(JupiterProjSurfelHost);
    const size_t off_bytes = tile_offsets.size() * sizeof(int32_t);
    const size_t idx_bytes = tile_indices.size() * sizeof(int32_t);
    const size_t rgb_bytes = total_pix * 3u * sizeof(float);
    const size_t dep_bytes = out_depth ? (total_pix * sizeof(float)) : 64u;

    JupiterScopedBuf b_proj(st, proj_bytes);
    JupiterScopedBuf b_off(st, off_bytes);
    JupiterScopedBuf b_idx(st, idx_bytes);
    JupiterScopedBuf b_rgb(st, rgb_bytes);
    JupiterScopedBuf b_dep(st, dep_bytes);

    if (!b_proj.buf || !b_off.buf || !b_idx.buf || !b_rgb.buf || !b_dep.buf) {
      return -21;
    }

    std::memcpy([b_proj.buf contents], proj.data(), proj_bytes);
    std::memcpy([b_off.buf contents], tile_offsets.data(), off_bytes);
    std::memcpy([b_idx.buf contents], tile_indices.data(), idx_bytes);

    JupiterSplatParamsHost P{};
    P.width = width;
    P.height = height;
    P.tiles_x = (width + 15) / 16;
    P.tiles_y = (height + 15) / 16;
    P.write_depth = (out_depth != nullptr) ? 1 : 0;

    id<MTLCommandBuffer> cmd = [st.queue commandBuffer];
    id<MTLComputeCommandEncoder> enc = [cmd computeCommandEncoder];
    if (!cmd || !enc) {
      return -22;
    }

    [enc setComputePipelineState:st.pso_splat];
    [enc setBuffer:b_proj.buf offset:0 atIndex:0];
    [enc setBuffer:b_off.buf offset:0 atIndex:1];
    [enc setBuffer:b_idx.buf offset:0 atIndex:2];
    [enc setBuffer:b_rgb.buf offset:0 atIndex:3];
    [enc setBuffer:b_dep.buf offset:0 atIndex:4];
    [enc setBytes:&P length:sizeof(P) atIndex:5];
    [enc dispatchThreads:MTLSizeMake(NSUInteger(width), NSUInteger(height), 1)
        threadsPerThreadgroup:MTLSizeMake(16, 16, 1)];
    [enc endEncoding];
    [cmd commit];
    [cmd waitUntilCompleted];

    if ([cmd status] != MTLCommandBufferStatusCompleted) {
      return -23;
    }
    std::memcpy(out_rgb, [b_rgb.buf contents], rgb_bytes);
    if (out_depth) {
      std::memcpy(out_depth, [b_dep.buf contents], total_pix * sizeof(float));
    }
    return ANGELO_GPUSIM_BACKEND_METAL;
  }
}

}  // extern "C"

#endif /* __APPLE__ */
