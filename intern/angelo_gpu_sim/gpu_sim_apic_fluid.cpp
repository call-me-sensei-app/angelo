/* SPDX-FileCopyrightText: 2026 espresso-pour-sim contributors (MIT reference math)
 * SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * Angelo v4.1.0 Cross-Platform Sparse 8x8x8-Tiled APIC Liquid (with Coupled MGPCG Pressure +
 * Free-Surface Capillary Surface Tension + Continuous Pour Inflow + Arbitrary Mesh Colliders +
 * Watertight Marching Cubes) & BFECC/MacCormack Steam/Smoke Engine.
 *
 * 5-backend dispatch: Apple Metal (macOS), NVIDIA CUDA (Win/Linux), AMD HIP (Win/Linux),
 * Intel oneAPI/SYCL (Win/Linux), and multi-threaded C++17 CPU everywhere.
 */

#include "angelo_apic_fluid_api.h"
#include "angelo_mars_forge_api.h"
#include "gpu_sim_apic_fluid_internal.h"
#include "gpu_sim_internal.h"
#include "gpu_sim_parallel.hh"

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <thread>
#include <limits>
#include <vector>

/* Cross-platform ABI layout checks matching gpu_sim_apic_fluid_bridge.py ctypes structs. */
static_assert(sizeof(AngeloApicLatheRing) == 16, "AngeloApicLatheRing ABI size mismatch");
static_assert(sizeof(AngeloApicFrameStats) == 68, "AngeloApicFrameStats ABI size mismatch");
static_assert(sizeof(AngeloApicMeshParams) == 32, "AngeloApicMeshParams ABI size mismatch");

namespace {

constexpr int32_t kTileSide = 8;
constexpr int32_t kTileCells = 512; /* 8 * 8 * 8 */
constexpr float kPi = 3.14159265358979323846f;

static inline float clampf(float x, float lo, float hi)
{
  return x < lo ? lo : (x > hi ? hi : x);
}

static inline int32_t clampi(int32_t x, int32_t lo, int32_t hi)
{
  return x < lo ? lo : (x > hi ? hi : x);
}

static inline float smoothstepf(float a, float b, float x)
{
  if (std::fabs(b - a) < 1e-12f) {
    return x >= b ? 1.0f : 0.0f;
  }
  float t = clampf((x - a) / (b - a), 0.0f, 1.0f);
  return t * t * (3.0f - 2.0f * t);
}

/* Smooth Gaussian open-fraction CDF matching sub-cell solid occupancy (0 inside solid, 1 open). */
static inline float phi_open_cdf(float phi_cells)
{
  /* 0.5 * (1 + erf(phi / (sqrt(2) * 0.6))) */
  return 0.5f * (1.0f + std::erff(phi_cells * 1.1785113f));
}

static inline uint32_t hash_u32(uint32_t x)
{
  x ^= x >> 16u;
  x *= 0x7feb352du;
  x ^= x >> 15u;
  x *= 0x846ca68bu;
  x ^= x >> 16u;
  return x;
}

static inline float hash_f01(uint32_t x)
{
  return float(hash_u32(x) & 0x00FFFFFFu) / 16777216.0f;
}

static inline float value_noise3(float x, float y, float z, uint32_t seed)
{
  int32_t ix = int32_t(std::floor(x));
  int32_t iy = int32_t(std::floor(y));
  int32_t iz = int32_t(std::floor(z));
  float fx = x - float(ix);
  float fy = y - float(iy);
  float fz = z - float(iz);
  float ux = fx * fx * (3.0f - 2.0f * fx);
  float uy = fy * fy * (3.0f - 2.0f * fy);
  float uz = fz * fz * (3.0f - 2.0f * fz);
  auto h3 = [&](int32_t a, int32_t b, int32_t c) -> float {
    uint32_t k = uint32_t(a) * 374761393u ^ uint32_t(b) * 668265263u ^
                 uint32_t(c) * 2147483647u ^ (seed * 1597334677u);
    return hash_f01(k) * 2.0f - 1.0f;
  };
  float c000 = h3(ix, iy, iz), c100 = h3(ix + 1, iy, iz);
  float c010 = h3(ix, iy + 1, iz), c110 = h3(ix + 1, iy + 1, iz);
  float c001 = h3(ix, iy, iz + 1), c101 = h3(ix + 1, iy, iz + 1);
  float c011 = h3(ix, iy + 1, iz + 1), c111 = h3(ix + 1, iy + 1, iz + 1);
  float c00 = c000 + (c100 - c000) * ux;
  float c10 = c010 + (c110 - c010) * ux;
  float c01 = c001 + (c101 - c001) * ux;
  float c11 = c011 + (c111 - c011) * ux;
  float c0 = c00 + (c10 - c00) * uy;
  float c1 = c01 + (c11 - c01) * uy;
  return c0 + (c1 - c0) * uz;
}

static inline void curl_noise_2oct(float x, float y, float z, float t, uint32_t seed,
                                   float &cx, float &cy, float &cz)
{
  const float eps = 0.05f;
  auto pot = [&](float px, float py, float pz, float &ax, float &ay, float &az) {
    float s1 = 1.0f, s2 = 0.5f;
    ax = s1 * value_noise3(px + t * 0.6f, py, pz - t * 0.4f, seed + 11u) +
         s2 * value_noise3(px * 2.03f - t * 0.9f, py * 2.03f, pz * 2.03f, seed + 13u);
    ay = s1 * value_noise3(px, py + t * 0.5f, pz + 17.3f, seed + 29u) +
         s2 * value_noise3(px * 2.03f, py * 2.03f + t * 0.8f, pz * 2.03f + 31.1f, seed + 31u);
    az = s1 * value_noise3(px - 11.7f, py, pz + t * 0.7f, seed + 47u) +
         s2 * value_noise3(px * 2.03f - 19.3f, py * 2.03f, pz * 2.03f + t * 1.1f, seed + 53u);
  };
  float axp, ayp, azp, axm, aym, azm;
  pot(x + eps, y, z, axp, ayp, azp);
  pot(x - eps, y, z, axm, aym, azm);
  float day_dx = (ayp - aym) / (2.0f * eps);
  float daz_dx = (azp - azm) / (2.0f * eps);
  pot(x, y + eps, z, axp, ayp, azp);
  pot(x, y - eps, z, axm, aym, azm);
  float dax_dy = (axp - axm) / (2.0f * eps);
  float daz_dy = (azp - azm) / (2.0f * eps);
  pot(x, y, z + eps, axp, ayp, azp);
  pot(x, y, z - eps, axm, aym, azm);
  float dax_dz = (axp - axm) / (2.0f * eps);
  float day_dz = (ayp - aym) / (2.0f * eps);
  cx = daz_dy - day_dz;
  cy = dax_dz - daz_dx;
  cz = day_dx - dax_dy;
}

/* Point-to-triangle squared distance + closest point (Ericson real-time collision). */
static inline float point_tri_dist2(float px, float py, float pz,
                                    const float *t,
                                    float &qx, float &qy, float &qz)
{
  const float ax = t[0], ay = t[1], az = t[2];
  const float bx = t[3], by = t[4], bz = t[5];
  const float cx = t[6], cy = t[7], cz = t[8];
  const float abx = bx - ax, aby = by - ay, abz = bz - az;
  const float acx = cx - ax, acy = cy - ay, acz = cz - az;
  const float apx = px - ax, apy = py - ay, apz = pz - az;
  const float d1 = abx * apx + aby * apy + abz * apz;
  const float d2 = acx * apx + acy * apy + acz * apz;
  if (d1 <= 0.0f && d2 <= 0.0f) {
    qx = ax; qy = ay; qz = az;
    return apx * apx + apy * apy + apz * apz;
  }
  const float bpx = px - bx, bpy = py - by, bpz = pz - bz;
  const float d3 = abx * bpx + aby * bpy + abz * bpz;
  const float d4 = acx * bpx + acy * bpy + acz * bpz;
  if (d3 >= 0.0f && d4 <= d3) {
    qx = bx; qy = by; qz = bz;
    return bpx * bpx + bpy * bpy + bpz * bpz;
  }
  const float vc = d1 * d4 - d3 * d2;
  if (vc <= 0.0f && d1 >= 0.0f && d3 <= 0.0f) {
    const float v = d1 / std::max(1e-12f, d1 - d3);
    qx = ax + v * abx; qy = ay + v * aby; qz = az + v * abz;
    return (px - qx) * (px - qx) + (py - qy) * (py - qy) + (pz - qz) * (pz - qz);
  }
  const float cpx = px - cx, cpy = py - cy, cpz = pz - cz;
  const float d5 = abx * cpx + aby * cpy + abz * cpz;
  const float d6 = acx * cpx + acy * cpy + acz * cpz;
  if (d6 >= 0.0f && d5 <= d6) {
    qx = cx; qy = cy; qz = cz;
    return cpx * cpx + cpy * cpy + cpz * cpz;
  }
  const float vb = d5 * d2 - d1 * d6;
  if (vb <= 0.0f && d2 >= 0.0f && d6 <= 0.0f) {
    const float w = d2 / std::max(1e-12f, d2 - d6);
    qx = ax + w * acx; qy = ay + w * acy; qz = az + w * acz;
    return (px - qx) * (px - qx) + (py - qy) * (py - qy) + (pz - qz) * (pz - qz);
  }
  const float va = d3 * d6 - d5 * d4;
  if (va <= 0.0f && (d4 - d3) >= 0.0f && (d5 - d6) >= 0.0f) {
    const float w = (d4 - d3) / std::max(1e-12f, (d4 - d3) + (d5 - d6));
    qx = bx + w * (cx - bx); qy = by + w * (cy - by); qz = bz + w * (cz - bz);
    return (px - qx) * (px - qx) + (py - qy) * (py - qy) + (pz - qz) * (pz - qz);
  }
  const float denom = 1.0f / std::max(1e-12f, va + vb + vc);
  const float v = vb * denom;
  const float w = vc * denom;
  qx = ax + abx * v + acx * w;
  qy = ay + aby * v + acy * w;
  qz = az + abz * v + acz * w;
  return (px - qx) * (px - qx) + (py - qy) * (py - qy) + (pz - qz) * (pz - qz);
}

/* ==================== SPARSE-TILED APIC LIQUID STATE ==================== */

struct CoarseLevel {
  int32_t nx = 0, ny = 0, nz = 0;
  std::vector<float> rhs;
  std::vector<float> p;
  std::vector<float> res;
  std::vector<uint8_t> active;
  std::vector<uint8_t> solid;
};

static inline void atomic_add_f32_cpu(float *addr, float val)
{
  if (val == 0.0f || !std::isfinite(val)) return;
  static_assert(sizeof(float) == sizeof(uint32_t), "IEEE-754 float required");
  auto *uaddr = reinterpret_cast<std::atomic<uint32_t> *>(addr);
  uint32_t expected = uaddr->load(std::memory_order_relaxed);
  for (;;) {
    float cur = 0.0f;
    std::memcpy(&cur, &expected, sizeof(float));
    float next = cur + val;
    uint32_t desired = 0;
    std::memcpy(&desired, &next, sizeof(float));
    if (uaddr->compare_exchange_weak(
            expected, desired, std::memory_order_relaxed, std::memory_order_relaxed))
    {
      break;
    }
  }
}

}  // namespace

struct AngeloApicSim {
  AngeloApicFluidDesc desc{};
  int32_t requested_backend = ANGELO_GPUSIM_BACKEND_AUTO;
  int32_t active_backend = ANGELO_GPUSIM_BACKEND_CPU;

  /* Logical grid rounded to multiples of 8 (8x8x8 sparse tiles). */
  int32_t nx = 0, ny = 0, nz = 0;
  int32_t bx = 0, by = 0, bz = 0;
  int32_t max_tiles = 0;
  int32_t active_tiles = 0;
  int32_t last_tiles_required = 0;
  int32_t step_counter = 0;
  uint64_t emit_seq = 0;
  double volume_debt = 0.0;
  float pool_level_z = 0.0f;
  bool pool_valid = false;
  float last_max_speed = 0.0f;
  float last_sim_time = 0.0f;
  int32_t last_collider_hits = 0;
  bool cpu_grid_ready = false;
  bool readback_grid_ready = false;

  /* Particle SoA buffers (CPU mirror / authoritative when running on CPU). */
  int32_t count = 0;
  int32_t capacity = 0;
  std::vector<float> pos;  /* [capacity * 3] */
  std::vector<float> vel;  /* [capacity * 3] */
  std::vector<float> C;    /* [capacity * 9] affine velocity matrix */
  std::vector<float> age;  /* [capacity] birth time (s) */

  /* Sparse 8x8x8 tile lookup & coordinates. */
  std::vector<int32_t> tile_map;     /* [bz * by * bx] -> tile idx or -1 */
  std::vector<int32_t> tile_coords;  /* [max_tiles * 3] = (tx, ty, tz) */

  /* Sparse tile cell buffers ([max_tiles * 512]). Allocated lazily for CPU or readback. */
  std::vector<float> u, v, w;
  std::vector<float> u_w, v_w, w_w;
  std::vector<float> u2, v2, w2;
  std::vector<float> rho, c1, c2, kap, kap2;
  std::vector<float> p, rhs, r, z, d, Ap;
  std::vector<float> age_grid;
  std::vector<uint8_t> fluid_mask;
  std::vector<uint8_t> face_valid_u, face_valid_v, face_valid_w;
  std::vector<uint8_t> face_valid_u2, face_valid_v2, face_valid_w2;

  /* Coarse multigrid V-cycle hierarchy (dense grids starting at nx/2 x ny/2 x nz/2). */
  std::vector<CoarseLevel> mg_levels;

  /* Static solid collider SDF & open fraction (composed union of lathe + mesh SDF). */
  bool has_solid = false;
  bool has_dense_solid = false;
  std::vector<float> solid_phi;   /* dense [nz*ny*nx] when n3 <= 67M; >0 open, <0 solid */
  std::vector<float> solid_open;  /* dense [nz*ny*nx] when n3 <= 67M; [0, 1] open frac */

  /* Analytic lathe vessel (always available at any resolution including 512^3!). */
  bool has_lathe = false;
  float lathe_center_xy[2] = {0.0f, 0.0f};
  float lathe_floor_z = 0.0f;
  std::vector<AngeloApicLatheRing> lathe_rings;

  /* Scalable mesh collider SDF (sampled at world coords; capped <= 256^3 for 512^3 safety). */
  bool has_mesh_sdf = false;
  int32_t msdf_nx = 0, msdf_ny = 0, msdf_nz = 0;
  float msdf_dx[3] = {1.0f, 1.0f, 1.0f};
  std::vector<float> mesh_solid_phi;

  /* Optional GPU backend context. */
  const AngeloApicBackendVTable *gpu_vt = nullptr;
  AngeloApicGpuContext *gpu_ctx = nullptr;
  bool gpu_particles_dirty = true;
  bool gpu_solid_dirty = false;

  bool ensure_readback_buffers()
  {
    if (readback_grid_ready) return true;
    try {
      tile_map.assign(size_t(bx) * size_t(by) * size_t(bz), -1);
      tile_coords.assign(size_t(max_tiles) * 3u, 0);
      const size_t pool_cells = size_t(max_tiles) * size_t(kTileCells);
      c1.assign(pool_cells, 0.0f);
      u.assign(pool_cells, 0.0f);
      v.assign(pool_cells, 0.0f);
      w.assign(pool_cells, 0.0f);
      age_grid.assign(pool_cells, 0.0f);
      readback_grid_ready = true;
      return true;
    }
    catch (...) {
      return false;
    }
  }

  bool ensure_cpu_buffers()
  {
    if (cpu_grid_ready) return true;
    if (!ensure_readback_buffers()) return false;
    try {
      const size_t pool_cells = size_t(max_tiles) * size_t(kTileCells);
      u_w.assign(pool_cells, 0.0f); v_w.assign(pool_cells, 0.0f); w_w.assign(pool_cells, 0.0f);
      u2.assign(pool_cells, 0.0f); v2.assign(pool_cells, 0.0f); w2.assign(pool_cells, 0.0f);
      rho.assign(pool_cells, 0.0f); c2.assign(pool_cells, 0.0f);
      kap.assign(pool_cells, 0.0f); kap2.assign(pool_cells, 0.0f);
      p.assign(pool_cells, 0.0f); rhs.assign(pool_cells, 0.0f); r.assign(pool_cells, 0.0f);
      z.assign(pool_cells, 0.0f); d.assign(pool_cells, 0.0f); Ap.assign(pool_cells, 0.0f);
      fluid_mask.assign(pool_cells, 0u);
      face_valid_u.assign(pool_cells, 0u);
      face_valid_v.assign(pool_cells, 0u);
      face_valid_w.assign(pool_cells, 0u);
      face_valid_u2.assign(pool_cells, 0u);
      face_valid_v2.assign(pool_cells, 0u);
      face_valid_w2.assign(pool_cells, 0u);
      init_mg_levels();
      cpu_grid_ready = true;
      return true;
    }
    catch (...) {
      return false;
    }
  }

  inline float eval_lathe_phi(float wx, float wy, float wz) const
  {
    if (!has_lathe || lathe_rings.size() < 2u) return 1e3f;
    const float z_top = lathe_rings.back().z_m;
    float r_in = lathe_rings.back().r_inner_m;
    float r_out = lathe_rings.back().r_outer_m;
    if (wz <= lathe_rings[0].z_m) {
      r_in = lathe_rings[0].r_inner_m;
      r_out = lathe_rings[0].r_outer_m;
    }
    else if (wz < z_top) {
      for (size_t m = 0; m + 1 < lathe_rings.size(); ++m) {
        if (wz >= lathe_rings[m].z_m && wz <= lathe_rings[m + 1].z_m) {
          float t = (wz - lathe_rings[m].z_m) / std::max(1e-7f, lathe_rings[m + 1].z_m - lathe_rings[m].z_m);
          r_in = lathe_rings[m].r_inner_m + t * (lathe_rings[m + 1].r_inner_m - lathe_rings[m].r_inner_m);
          r_out = lathe_rings[m].r_outer_m + t * (lathe_rings[m + 1].r_outer_m - lathe_rings[m].r_outer_m);
          break;
        }
      }
    }
    float px = wx - lathe_center_xy[0];
    float py = wy - lathe_center_xy[1];
    float r = std::sqrt(px * px + py * py);
    if (wz < lathe_floor_z) {
      if (r <= r_out) return wz - lathe_floor_z;
      return std::hypot(r - r_out, std::max(0.0f, lathe_rings[0].z_m - wz));
    }
    if (wz <= z_top) {
      if (r < r_in) return std::min(r_in - r, wz - lathe_floor_z);
      if (r <= r_out) return -std::min({r - r_in, r_out - r, z_top - wz});
      return r - r_out;
    }
    float dr = (r < r_in) ? (r_in - r) : ((r > r_out) ? (r - r_out) : 0.0f);
    return std::hypot(dr, wz - z_top);
  }

  inline float eval_mesh_sdf_world(float wx, float wy, float wz) const
  {
    if (!has_mesh_sdf || mesh_solid_phi.empty()) return 1e3f;
    float fx = clampf((wx - desc.domain_min[0]) / msdf_dx[0] - 0.5f, 0.0f, float(msdf_nx - 1) - 1e-4f);
    float fy = clampf((wy - desc.domain_min[1]) / msdf_dx[1] - 0.5f, 0.0f, float(msdf_ny - 1) - 1e-4f);
    float fz = clampf((wz - desc.domain_min[2]) / msdf_dx[2] - 0.5f, 0.0f, float(msdf_nz - 1) - 1e-4f);
    int32_t i0 = int32_t(fx), j0 = int32_t(fy), k0 = int32_t(fz);
    int32_t i1 = std::min(msdf_nx - 1, i0 + 1);
    int32_t j1 = std::min(msdf_ny - 1, j0 + 1);
    int32_t k1 = std::min(msdf_nz - 1, k0 + 1);
    float tx = fx - float(i0), ty = fy - float(j0), tz = fz - float(k0);
    auto at = [&](int32_t a, int32_t b, int32_t c) -> float {
      return mesh_solid_phi[(size_t(c) * size_t(msdf_ny) + size_t(b)) * size_t(msdf_nx) + size_t(a)];
    };
    float c00 = at(i0, j0, k0) + (at(i1, j0, k0) - at(i0, j0, k0)) * tx;
    float c10 = at(i0, j1, k0) + (at(i1, j1, k0) - at(i0, j1, k0)) * tx;
    float c01 = at(i0, j0, k1) + (at(i1, j0, k1) - at(i0, j0, k1)) * tx;
    float c11 = at(i0, j1, k1) + (at(i1, j1, k1) - at(i0, j1, k1)) * tx;
    float c0 = c00 + (c10 - c00) * ty;
    float c1v = c01 + (c11 - c01) * ty;
    return c0 + (c1v - c0) * tz;
  }

  inline float eval_composed_phi(float wx, float wy, float wz) const
  {
    float p_l = has_lathe ? eval_lathe_phi(wx, wy, wz) : 1e3f;
    float p_m = has_mesh_sdf ? eval_mesh_sdf_world(wx, wy, wz) : 1e3f;
    return std::min(p_l, p_m);
  }

  bool rebuild_dense_solid_if_fits()
  {
    has_solid = (has_lathe || has_mesh_sdf);
    if (!has_solid) {
      has_dense_solid = false;
      solid_phi.clear();
      solid_open.clear();
      return true;
    }
    const size_t n3 = size_t(nx) * size_t(ny) * size_t(nz);
    if (n3 > 67108864u) {
      /* Sparse analytic / coarse-mesh evaluation handles 512^3 cleanly with zero OOM! */
      has_dense_solid = false;
      solid_phi.clear();
      solid_open.clear();
      return true;
    }
    try {
      solid_phi.resize(n3);
      solid_open.resize(n3);
    }
    catch (...) {
      has_dense_solid = false;
      solid_phi.clear();
      solid_open.clear();
      return false;
    }
    const float dx = desc.dx;
    angelo_gpu_sim::parallel_for(nz, [&](int32_t k0, int32_t k1) {
      for (int32_t k = k0; k < k1; ++k) {
        float wz = desc.domain_min[2] + (float(k) + 0.5f) * dx;
        for (int32_t j = 0; j < ny; ++j) {
          float wy = desc.domain_min[1] + (float(j) + 0.5f) * dx;
          for (int32_t i = 0; i < nx; ++i) {
            float wx = desc.domain_min[0] + (float(i) + 0.5f) * dx;
            float phi = eval_composed_phi(wx, wy, wz);
            size_t idx = (size_t(k) * size_t(ny) + size_t(j)) * size_t(nx) + size_t(i);
            solid_phi[idx] = phi;
            solid_open[idx] = phi_open_cdf(phi / dx);
          }
        }
      }
    }, 1);
    has_dense_solid = true;
    return true;
  }

  inline int32_t tile_at(int32_t i, int32_t j, int32_t k, int32_t &local) const
  {
    if (i < 0 || j < 0 || k < 0 || i >= nx || j >= ny || k >= nz) {
      local = 0;
      return -1;
    }
    const int32_t tx = i >> 3, ty = j >> 3, tz = k >> 3;
    const int32_t tid = tile_map[(size_t(tz) * size_t(by) + size_t(ty)) * size_t(bx) + size_t(tx)];
    if (tid < 0) {
      local = 0;
      return -1;
    }
    local = ((k & 7) << 6) | ((j & 7) << 3) | (i & 7);
    return tid;
  }

  inline int32_t cell_slot(int32_t i, int32_t j, int32_t k) const
  {
    int32_t local = 0;
    int32_t tid = tile_at(i, j, k, local);
    return tid < 0 ? -1 : (tid * kTileCells + local);
  }

  inline float get_solid_open(int32_t i, int32_t j, int32_t k) const
  {
    if (!has_solid) return 1.0f;
    if (i < 0 || j < 0 || k < 0 || i >= nx || j >= ny || k >= nz) return 0.0f;
    if (has_dense_solid) {
      return solid_open[(size_t(k) * size_t(ny) + size_t(j)) * size_t(nx) + size_t(i)];
    }
    float wx = desc.domain_min[0] + (float(i) + 0.5f) * desc.dx;
    float wy = desc.domain_min[1] + (float(j) + 0.5f) * desc.dx;
    float wz = desc.domain_min[2] + (float(k) + 0.5f) * desc.dx;
    return phi_open_cdf(eval_composed_phi(wx, wy, wz) / desc.dx);
  }

  inline float sample_solid_phi(float wx, float wy, float wz,
                                float &gx, float &gy, float &gz) const
  {
    if (!has_solid) {
      gx = 0.0f; gy = 0.0f; gz = 1.0f;
      return 1e3f;
    }
    if (!has_dense_solid) {
      const float eps = std::max(1e-5f, desc.dx * 0.25f);
      float val = eval_composed_phi(wx, wy, wz);
      float dx0 = eval_composed_phi(wx + eps, wy, wz) - eval_composed_phi(wx - eps, wy, wz);
      float dy0 = eval_composed_phi(wx, wy + eps, wz) - eval_composed_phi(wx, wy - eps, wz);
      float dz0 = eval_composed_phi(wx, wy, wz + eps) - eval_composed_phi(wx, wy, wz - eps);
      float len = std::sqrt(dx0 * dx0 + dy0 * dy0 + dz0 * dz0);
      if (len > 1e-8f) { gx = dx0 / len; gy = dy0 / len; gz = dz0 / len; }
      else { gx = 0.0f; gy = 0.0f; gz = 1.0f; }
      return val;
    }
    const float inv_dx = 1.0f / desc.dx;
    float fx = clampf((wx - desc.domain_min[0]) * inv_dx - 0.5f, 0.0f, float(nx - 1) - 1e-4f);
    float fy = clampf((wy - desc.domain_min[1]) * inv_dx - 0.5f, 0.0f, float(ny - 1) - 1e-4f);
    float fz = clampf((wz - desc.domain_min[2]) * inv_dx - 0.5f, 0.0f, float(nz - 1) - 1e-4f);
    int32_t i0 = int32_t(fx), j0 = int32_t(fy), k0 = int32_t(fz);
    int32_t i1 = std::min(nx - 1, i0 + 1);
    int32_t j1 = std::min(ny - 1, j0 + 1);
    int32_t k1 = std::min(nz - 1, k0 + 1);
    float tx = fx - float(i0), ty = fy - float(j0), tz = fz - float(k0);
    auto at = [&](int32_t a, int32_t b, int32_t c) -> float {
      return solid_phi[(size_t(c) * size_t(ny) + size_t(b)) * size_t(nx) + size_t(a)];
    };
    float c000 = at(i0, j0, k0), c100 = at(i1, j0, k0);
    float c010 = at(i0, j1, k0), c110 = at(i1, j1, k0);
    float c001 = at(i0, j0, k1), c101 = at(i1, j0, k1);
    float c011 = at(i0, j1, k1), c111 = at(i1, j1, k1);
    float c00 = c000 + (c100 - c000) * tx;
    float c10 = c010 + (c110 - c010) * tx;
    float c01 = c001 + (c101 - c001) * tx;
    float c11 = c011 + (c111 - c011) * tx;
    float c0 = c00 + (c10 - c00) * ty;
    float c1 = c01 + (c11 - c01) * ty;
    float val = c0 + (c1 - c0) * tz;
    float dx0 = ((c100 - c000) * (1.0f - ty) + (c110 - c010) * ty) * (1.0f - tz) +
                ((c101 - c001) * (1.0f - ty) + (c111 - c011) * ty) * tz;
    float dy0 = (c10 - c00) * (1.0f - tz) + (c11 - c01) * tz;
    float dz0 = c1 - c0;
    float len = std::sqrt(dx0 * dx0 + dy0 * dy0 + dz0 * dz0);
    if (len > 1e-8f) {
      gx = dx0 / len; gy = dy0 / len; gz = dz0 / len;
    }
    else {
      gx = 0.0f; gy = 0.0f; gz = 1.0f;
    }
    return val;
  }

  void init_mg_levels()
  {
    mg_levels.clear();
    int32_t lx = std::max(4, nx / 2);
    int32_t ly = std::max(4, ny / 2);
    int32_t lz = std::max(4, nz / 2);
    for (int32_t lvl = 0; lvl < 5; ++lvl) {
      if (size_t(lx) * size_t(ly) * size_t(lz) > 2097152u) {
        lx = std::max(4, lx / 2);
        ly = std::max(4, ly / 2);
        lz = std::max(4, lz / 2);
        continue;
      }
      CoarseLevel cl;
      cl.nx = lx; cl.ny = ly; cl.nz = lz;
      const size_t n3 = size_t(lx) * size_t(ly) * size_t(lz);
      cl.rhs.assign(n3, 0.0f);
      cl.p.assign(n3, 0.0f);
      cl.res.assign(n3, 0.0f);
      cl.active.assign(n3, 0u);
      cl.solid.assign(n3, 0u);
      mg_levels.push_back(std::move(cl));
      if (std::min({lx, ly, lz}) <= 4) {
        break;
      }
      lx = std::max(4, lx / 2);
      ly = std::max(4, ly / 2);
      lz = std::max(4, lz / 2);
    }
  }
};

namespace {

/* ==================== CPU SPARSE-TILED APIC SUBSTEP PIPELINE ==================== */

static void apic_cpu_emit(AngeloApicSim &S, const AngeloApicFrameParams &fp, float dt, float t_now)
{
  if (S.desc.emitter_mode != ANGELO_APIC_EMITTER_POUR_STREAM || !fp.emit_active) {
    return;
  }
  if (fp.flow_rate_m3_s <= 0.0f || fp.inflow_radius_m <= 0.0f || S.count >= S.capacity) {
    return;
  }
  /* Natural multi-frequency espresso/stream flow flutter + subtle spout lateral wander. */
  float flutter = 1.0f;
  if (fp.flutter_amp > 1e-5f) {
    float s = 0.0f;
    for (int32_t m = 1; m <= 6; ++m) {
      float freq = 1.7f * float(m) * float(m) * 0.55f + 0.9f * float(m);
      float ph = float(hash_u32(uint32_t(S.desc.seed + m * 97))) * (2.0f * kPi / 4294967296.0f);
      s += std::sin(2.0f * kPi * freq * t_now + ph) / float(m);
    }
    flutter = clampf(1.0f + fp.flutter_amp * 0.45f * s, 0.6f, 1.4f);
  }
  float wx_off = 0.0f, wy_off = 0.0f;
  if (fp.wander_amp_m > 1e-7f) {
    wx_off = fp.wander_amp_m * std::sin(2.0f * kPi * 1.15f * t_now + 0.4f);
    wy_off = fp.wander_amp_m * std::cos(2.0f * kPi * 0.87f * t_now + 1.7f);
  }
  const double vp = (double(S.desc.dx) * double(S.desc.dx) * double(S.desc.dx)) /
                    double(std::max(1, S.desc.particles_per_cell));
  const double target_vol = double(fp.flow_rate_m3_s) * double(flutter) * double(dt) + S.volume_debt;
  int32_t n_emit = int32_t(std::floor(target_vol / std::max(1e-18, vp)));
  if (n_emit <= 0) {
    S.volume_debt = target_vol;
    return;
  }
  const int32_t avail = S.capacity - S.count;
  if (n_emit > avail) {
    n_emit = avail;
  }
  S.volume_debt = std::max(0.0, target_vol - double(n_emit) * vp);

  const float r_orif = fp.inflow_radius_m;
  const float vz_mag = std::fabs(fp.inflow_vel[2]);
  const float dz_slab = std::max(S.desc.dx * 0.5f, vz_mag * dt);
  constexpr float kGoldenAngle = 2.39996322972865332f;

  for (int32_t k = 0; k < n_emit; ++k) {
    const uint64_t seq = S.emit_seq++;
    const float u0 = (float(k) + 0.5f) / float(n_emit);
    const float rad = r_orif * std::sqrt(clampf(hash_f01(uint32_t(seq * 3u + 1u)), 0.0f, 0.995f));
    const float ang = float(seq) * kGoldenAngle + hash_f01(uint32_t(seq * 3u + 2u)) * 0.35f;
    const float px = fp.inflow_pos[0] + wx_off + rad * std::cos(ang);
    const float py = fp.inflow_pos[1] + wy_off + rad * std::sin(ang);
    const float pz = fp.inflow_pos[2] - u0 * dz_slab;
    const int32_t id = S.count++;
    S.pos[size_t(id) * 3 + 0] = px;
    S.pos[size_t(id) * 3 + 1] = py;
    S.pos[size_t(id) * 3 + 2] = pz;
    /* Mild laminar parabolic profile (slightly faster at core than wall). */
    const float par = 1.0f + 0.15f * (1.0f - (rad / std::max(1e-6f, r_orif)) * (rad / std::max(1e-6f, r_orif)));
    S.vel[size_t(id) * 3 + 0] = fp.inflow_vel[0];
    S.vel[size_t(id) * 3 + 1] = fp.inflow_vel[1];
    S.vel[size_t(id) * 3 + 2] = fp.inflow_vel[2] * par;
    std::memset(&S.C[size_t(id) * 9], 0, 9u * sizeof(float));
    S.age[size_t(id)] = t_now;
  }
}

static bool apic_cpu_retile(AngeloApicSim &S, const AngeloApicFrameParams *fp)
{
  const size_t n_blocks = size_t(S.bx) * size_t(S.by) * size_t(S.bz);
  std::vector<uint8_t> mark(n_blocks, 0u);
  const float inv_tile = 1.0f / (S.desc.dx * float(kTileSide));

  auto mark_halo = [&](int32_t tx, int32_t ty, int32_t tz) {
    for (int32_t dz = -1; dz <= 1; ++dz) {
      int32_t nz = tz + dz;
      if (nz < 0 || nz >= S.bz) continue;
      for (int32_t dy = -1; dy <= 1; ++dy) {
        int32_t ny = ty + dy;
        if (ny < 0 || ny >= S.by) continue;
        for (int32_t dx = -1; dx <= 1; ++dx) {
          int32_t nx = tx + dx;
          if (nx < 0 || nx >= S.bx) continue;
          mark[(size_t(nz) * size_t(S.by) + size_t(ny)) * size_t(S.bx) + size_t(nx)] = 1u;
        }
      }
    }
  };

  for (int32_t i = 0; i < S.count; ++i) {
    int32_t tx = clampi(int32_t(std::floor((S.pos[size_t(i) * 3 + 0] - S.desc.domain_min[0]) * inv_tile)), 0, S.bx - 1);
    int32_t ty = clampi(int32_t(std::floor((S.pos[size_t(i) * 3 + 1] - S.desc.domain_min[1]) * inv_tile)), 0, S.by - 1);
    int32_t tz = clampi(int32_t(std::floor((S.pos[size_t(i) * 3 + 2] - S.desc.domain_min[2]) * inv_tile)), 0, S.bz - 1);
    mark_halo(tx, ty, tz);
  }
  if (fp && S.desc.emitter_mode == ANGELO_APIC_EMITTER_POUR_STREAM && fp->emit_active) {
    int32_t tx = clampi(int32_t(std::floor((fp->inflow_pos[0] - S.desc.domain_min[0]) * inv_tile)), 0, S.bx - 1);
    int32_t ty = clampi(int32_t(std::floor((fp->inflow_pos[1] - S.desc.domain_min[1]) * inv_tile)), 0, S.by - 1);
    int32_t tz = clampi(int32_t(std::floor((fp->inflow_pos[2] - S.desc.domain_min[2]) * inv_tile)), 0, S.bz - 1);
    mark_halo(tx, ty, tz);
  }

  /* Count total required tiles FIRST so we NEVER silently truncate physics coverage! */
  int32_t required = 0;
  for (size_t idx = 0; idx < n_blocks; ++idx) {
    if (mark[idx]) ++required;
  }
  S.last_tiles_required = required;
  if (required > S.max_tiles) {
    return false;
  }

  std::fill(S.tile_map.begin(), S.tile_map.end(), -1);
  int32_t active = 0;
  for (int32_t tz = 0; tz < S.bz; ++tz) {
    for (int32_t ty = 0; ty < S.by; ++ty) {
      for (int32_t tx = 0; tx < S.bx; ++tx) {
        const size_t idx = (size_t(tz) * size_t(S.by) + size_t(ty)) * size_t(S.bx) + size_t(tx);
        if (mark[idx]) {
          S.tile_map[idx] = active;
          S.tile_coords[size_t(active) * 3 + 0] = tx;
          S.tile_coords[size_t(active) * 3 + 1] = ty;
          S.tile_coords[size_t(active) * 3 + 2] = tz;
          ++active;
        }
      }
    }
  }
  S.active_tiles = active;
  return true;
}

static void apic_cpu_p2g(AngeloApicSim &S)
{
  const size_t n_cells = size_t(S.active_tiles) * size_t(kTileCells);
  if (n_cells == 0) return;
  std::memset(S.u.data(), 0, n_cells * sizeof(float));
  std::memset(S.v.data(), 0, n_cells * sizeof(float));
  std::memset(S.w.data(), 0, n_cells * sizeof(float));
  std::memset(S.u_w.data(), 0, n_cells * sizeof(float));
  std::memset(S.v_w.data(), 0, n_cells * sizeof(float));
  std::memset(S.w_w.data(), 0, n_cells * sizeof(float));
  std::memset(S.rho.data(), 0, n_cells * sizeof(float));
  std::memset(S.age_grid.data(), 0, n_cells * sizeof(float));

  const float dx = S.desc.dx;
  const float inv_dx = 1.0f / dx;
  const float p_vol = 1.0f / float(std::max(1, S.desc.particles_per_cell));

  auto splat_axis = [&](int axis, float gx, float gy, float gz,
                        float px_c, float py_c, float pz_c,
                        float vx, float c0, float c1, float c2,
                        std::vector<float> &vel_buf, std::vector<float> &w_buf) {
    int32_t i0 = int32_t(std::floor(gx));
    int32_t j0 = int32_t(std::floor(gy));
    int32_t k0 = int32_t(std::floor(gz));
    float fx = gx - float(i0), fy = gy - float(j0), fz = gz - float(k0);
    float wx[2] = {1.0f - fx, fx};
    float wy[2] = {1.0f - fy, fy};
    float wz[2] = {1.0f - fz, fz};
    const float ox = (axis == 0) ? 0.0f : 0.5f;
    const float oy = (axis == 1) ? 0.0f : 0.5f;
    const float oz = (axis == 2) ? 0.0f : 0.5f;
    for (int32_t dk = 0; dk < 2; ++dk) {
      for (int32_t dj = 0; dj < 2; ++dj) {
        for (int32_t di = 0; di < 2; ++di) {
          int32_t s = S.cell_slot(i0 + di, j0 + dj, k0 + dk);
          if (s < 0) continue;
          float wt = wx[di] * wy[dj] * wz[dk];
          float dxf = (float(i0 + di) + ox - px_c) * dx;
          float dyf = (float(j0 + dj) + oy - py_c) * dx;
          float dzf = (float(k0 + dk) + oz - pz_c) * dx;
          float v_apic = vx + c0 * dxf + c1 * dyf + c2 * dzf;
          atomic_add_f32_cpu(&vel_buf[size_t(s)], wt * v_apic);
          atomic_add_f32_cpu(&w_buf[size_t(s)], wt);
        }
      }
    }
  };

  angelo_gpu_sim::parallel_for(S.count, [&](int32_t p0, int32_t p1) {
    for (int32_t p = p0; p < p1; ++p) {
      const float px_c = (S.pos[size_t(p) * 3 + 0] - S.desc.domain_min[0]) * inv_dx;
      const float py_c = (S.pos[size_t(p) * 3 + 1] - S.desc.domain_min[1]) * inv_dx;
      const float pz_c = (S.pos[size_t(p) * 3 + 2] - S.desc.domain_min[2]) * inv_dx;
      const float vx = S.vel[size_t(p) * 3 + 0];
      const float vy = S.vel[size_t(p) * 3 + 1];
      const float vz = S.vel[size_t(p) * 3 + 2];
      const float *Cp = &S.C[size_t(p) * 9];
      const float pa = S.age[size_t(p)];

      splat_axis(0, px_c, py_c - 0.5f, pz_c - 0.5f, px_c, py_c, pz_c, vx, Cp[0], Cp[1], Cp[2], S.u, S.u_w);
      splat_axis(1, px_c - 0.5f, py_c, pz_c - 0.5f, px_c, py_c, pz_c, vy, Cp[3], Cp[4], Cp[5], S.v, S.v_w);
      splat_axis(2, px_c - 0.5f, py_c - 0.5f, pz_c, px_c, py_c, pz_c, vz, Cp[6], Cp[7], Cp[8], S.w, S.w_w);

      /* Cell-center density & age splat. */
      float cx = px_c - 0.5f, cy = py_c - 0.5f, cz = pz_c - 0.5f;
      int32_t i0 = int32_t(std::floor(cx)), j0 = int32_t(std::floor(cy)), k0 = int32_t(std::floor(cz));
      float fx = cx - float(i0), fy = cy - float(j0), fz = cz - float(k0);
      float wx[2] = {1.0f - fx, fx}, wy[2] = {1.0f - fy, fy}, wz[2] = {1.0f - fz, fz};
      for (int32_t dk = 0; dk < 2; ++dk) {
        for (int32_t dj = 0; dj < 2; ++dj) {
          for (int32_t di = 0; di < 2; ++di) {
            int32_t s = S.cell_slot(i0 + di, j0 + dj, k0 + dk);
            if (s < 0) continue;
            float wt = wx[di] * wy[dj] * wz[dk] * p_vol;
            atomic_add_f32_cpu(&S.rho[size_t(s)], wt);
            atomic_add_f32_cpu(&S.age_grid[size_t(s)], wt * pa);
          }
        }
      }
    }
  }, 256);
}

/* Post-advection surface reconstruction: rebuilds c1 & age_grid from FINAL particle positions
 * so extracted Marching Cubes meshes have zero 1-substep lag vs. particles! */
static bool apic_cpu_rebuild_surface_field(AngeloApicSim &S)
{
  if (S.count <= 0) {
    S.active_tiles = 0;
    return true;
  }
  if (!apic_cpu_retile(S, nullptr)) {
    return false;
  }
  const int32_t nt = S.active_tiles;
  if (nt <= 0) return true;
  const size_t n_cells = size_t(nt) * size_t(kTileCells);
  std::memset(S.rho.data(), 0, n_cells * sizeof(float));
  std::memset(S.age_grid.data(), 0, n_cells * sizeof(float));
  std::memset(S.u.data(), 0, n_cells * sizeof(float));
  std::memset(S.v.data(), 0, n_cells * sizeof(float));
  std::memset(S.w.data(), 0, n_cells * sizeof(float));
  std::memset(S.u_w.data(), 0, n_cells * sizeof(float));
  std::memset(S.v_w.data(), 0, n_cells * sizeof(float));
  std::memset(S.w_w.data(), 0, n_cells * sizeof(float));

  const float inv_dx = 1.0f / S.desc.dx;
  const float p_vol = 1.0f / float(std::max(1, S.desc.particles_per_cell));
  angelo_gpu_sim::parallel_for(S.count, [&](int32_t p0, int32_t p1) {
    for (int32_t p = p0; p < p1; ++p) {
      const float px_c = (S.pos[size_t(p) * 3 + 0] - S.desc.domain_min[0]) * inv_dx;
      const float py_c = (S.pos[size_t(p) * 3 + 1] - S.desc.domain_min[1]) * inv_dx;
      const float pz_c = (S.pos[size_t(p) * 3 + 2] - S.desc.domain_min[2]) * inv_dx;
      const float vx = S.vel[size_t(p) * 3 + 0];
      const float vy = S.vel[size_t(p) * 3 + 1];
      const float vz = S.vel[size_t(p) * 3 + 2];
      const float pa = S.age[size_t(p)];
      float cx = px_c - 0.5f, cy = py_c - 0.5f, cz = pz_c - 0.5f;
      int32_t i0 = int32_t(std::floor(cx)), j0 = int32_t(std::floor(cy)), k0 = int32_t(std::floor(cz));
      float fx = cx - float(i0), fy = cy - float(j0), fz = cz - float(k0);
      float wx[2] = {1.0f - fx, fx}, wy[2] = {1.0f - fy, fy}, wz[2] = {1.0f - fz, fz};
      for (int32_t dk = 0; dk < 2; ++dk) {
        for (int32_t dj = 0; dj < 2; ++dj) {
          for (int32_t di = 0; di < 2; ++di) {
            int32_t s = S.cell_slot(i0 + di, j0 + dj, k0 + dk);
            if (s < 0) continue;
            float w0 = wx[di] * wy[dj] * wz[dk];
            float wt = w0 * p_vol;
            atomic_add_f32_cpu(&S.rho[size_t(s)], wt);
            atomic_add_f32_cpu(&S.age_grid[size_t(s)], wt * pa);
            atomic_add_f32_cpu(&S.u[size_t(s)], w0 * vx);
            atomic_add_f32_cpu(&S.v[size_t(s)], w0 * vy);
            atomic_add_f32_cpu(&S.w[size_t(s)], w0 * vz);
            atomic_add_f32_cpu(&S.u_w[size_t(s)], w0);
          }
        }
      }
    }
  }, 256);

  angelo_gpu_sim::parallel_for(nt, [&](int32_t t0, int32_t t1) {
    for (int32_t tid = t0; tid < t1; ++tid) {
      int32_t bx0 = S.tile_coords[size_t(tid) * 3 + 0] * kTileSide;
      int32_t by0 = S.tile_coords[size_t(tid) * 3 + 1] * kTileSide;
      int32_t bz0 = S.tile_coords[size_t(tid) * 3 + 2] * kTileSide;
      for (int32_t local = 0; local < kTileCells; ++local) {
        int32_t slot = tid * kTileCells + local;
        int32_t i = bx0 + (local & 7), j = by0 + ((local >> 3) & 7), k = bz0 + ((local >> 6) & 7);
        float oc = S.get_solid_open(i, j, k);
        S.c2[size_t(slot)] = std::min(1.0f, S.rho[size_t(slot)]) * oc;
        if (S.rho[size_t(slot)] > 1e-6f) S.age_grid[size_t(slot)] /= S.rho[size_t(slot)];
        if (S.u_w[size_t(slot)] > 1e-6f) {
          float iw = 1.0f / S.u_w[size_t(slot)];
          S.u[size_t(slot)] *= iw;
          S.v[size_t(slot)] *= iw;
          S.w[size_t(slot)] *= iw;
        }
      }
    }
  }, 1);

  angelo_gpu_sim::parallel_for(nt, [&](int32_t t0, int32_t t1) {
    for (int32_t tid = t0; tid < t1; ++tid) {
      int32_t bx0 = S.tile_coords[size_t(tid) * 3 + 0] * kTileSide;
      int32_t by0 = S.tile_coords[size_t(tid) * 3 + 1] * kTileSide;
      int32_t bz0 = S.tile_coords[size_t(tid) * 3 + 2] * kTileSide;
      for (int32_t local = 0; local < kTileCells; ++local) {
        int32_t slot = tid * kTileCells + local;
        int32_t i = bx0 + (local & 7), j = by0 + ((local >> 3) & 7), k = bz0 + ((local >> 6) & 7);
        float num = 0.0f, den = 0.0f;
        for (int32_t dz = -1; dz <= 1; ++dz) {
          float wz = (dz == 0) ? 0.5f : 0.25f;
          for (int32_t dy = -1; dy <= 1; ++dy) {
            float wy = (dy == 0) ? 0.5f : 0.25f;
            for (int32_t dx = -1; dx <= 1; ++dx) {
              float wx = (dx == 0) ? 0.5f : 0.25f;
              float wt = wx * wy * wz;
              float oc = S.get_solid_open(i + dx, j + dy, k + dz);
              den += wt * oc;
              int32_t ns = S.cell_slot(i + dx, j + dy, k + dz);
              if (ns >= 0) num += wt * S.c2[size_t(ns)];
            }
          }
        }
        float blurred = (den > 1e-4f) ? clampf(num / den, 0.0f, 1.0f) : 0.0f;
        /* Preserve thin 1-cell pour streams above iso=0.5 without shifting flat pool interfaces! */
        S.c1[size_t(slot)] = clampf(0.5f * S.c2[size_t(slot)] + 0.5f * blurred, 0.0f, 1.0f);
      }
    }
  }, 1);
  return true;
}

static void apic_cpu_extrapolate(AngeloApicSim &S, int32_t passes)
{
  const int32_t nt = S.active_tiles;
  if (nt <= 0) return;
  const size_t n_cells = size_t(nt) * size_t(kTileCells);
  for (int32_t pass = 0; pass < passes; ++pass) {
    std::memcpy(S.u2.data(), S.u.data(), n_cells * sizeof(float));
    std::memcpy(S.v2.data(), S.v.data(), n_cells * sizeof(float));
    std::memcpy(S.w2.data(), S.w.data(), n_cells * sizeof(float));
    std::memcpy(S.face_valid_u2.data(), S.face_valid_u.data(), n_cells);
    std::memcpy(S.face_valid_v2.data(), S.face_valid_v.data(), n_cells);
    std::memcpy(S.face_valid_w2.data(), S.face_valid_w.data(), n_cells);

    angelo_gpu_sim::parallel_for(nt, [&](int32_t t0, int32_t t1) {
      static constexpr int32_t kOff[6][3] = {{1,0,0},{-1,0,0},{0,1,0},{0,-1,0},{0,0,1},{0,0,-1}};
      for (int32_t tid = t0; tid < t1; ++tid) {
        int32_t bx0 = S.tile_coords[size_t(tid) * 3 + 0] * kTileSide;
        int32_t by0 = S.tile_coords[size_t(tid) * 3 + 1] * kTileSide;
        int32_t bz0 = S.tile_coords[size_t(tid) * 3 + 2] * kTileSide;
        for (int32_t local = 0; local < kTileCells; ++local) {
          int32_t slot = tid * kTileCells + local;
          int32_t i = bx0 + (local & 7);
          int32_t j = by0 + ((local >> 3) & 7);
          int32_t k = bz0 + ((local >> 6) & 7);
          auto extr = [&](const std::vector<float> &src, const std::vector<uint8_t> &val,
                          std::vector<float> &dst, std::vector<uint8_t> &nval) {
            if (val[size_t(slot)]) return;
            float sum = 0.0f;
            int32_t cnt = 0;
            for (int32_t m = 0; m < 6; ++m) {
              int32_t ns = S.cell_slot(i + kOff[m][0], j + kOff[m][1], k + kOff[m][2]);
              if (ns >= 0 && val[size_t(ns)]) {
                sum += src[size_t(ns)];
                ++cnt;
              }
            }
            if (cnt > 0) {
              dst[size_t(slot)] = sum / float(cnt);
              nval[size_t(slot)] = 1u;
            }
          };
          extr(S.u, S.face_valid_u, S.u2, S.face_valid_u2);
          extr(S.v, S.face_valid_v, S.v2, S.face_valid_v2);
          extr(S.w, S.face_valid_w, S.w2, S.face_valid_w2);
        }
      }
    }, 1);

    S.u.swap(S.u2); S.v.swap(S.v2); S.w.swap(S.w2);
    S.face_valid_u.swap(S.face_valid_u2);
    S.face_valid_v.swap(S.face_valid_v2);
    S.face_valid_w.swap(S.face_valid_w2);
  }
}

static void apic_cpu_enforce_solid_faces(AngeloApicSim &S, const AngeloApicFrameParams &fp)
{
  const int32_t nt = S.active_tiles;
  if (nt <= 0) return;
  const float dx = S.desc.dx;
  const bool spout_on = (S.desc.emitter_mode == ANGELO_APIC_EMITTER_POUR_STREAM && fp.emit_active);
  const float r2_spout = (fp.inflow_radius_m + dx) * (fp.inflow_radius_m + dx);

  angelo_gpu_sim::parallel_for(nt, [&](int32_t t0, int32_t t1) {
    for (int32_t tid = t0; tid < t1; ++tid) {
      int32_t bx0 = S.tile_coords[size_t(tid) * 3 + 0] * kTileSide;
      int32_t by0 = S.tile_coords[size_t(tid) * 3 + 1] * kTileSide;
      int32_t bz0 = S.tile_coords[size_t(tid) * 3 + 2] * kTileSide;
      for (int32_t local = 0; local < kTileCells; ++local) {
        int32_t slot = tid * kTileCells + local;
        int32_t i = bx0 + (local & 7);
        int32_t j = by0 + ((local >> 3) & 7);
        int32_t k = bz0 + ((local >> 6) & 7);
        float oc = S.get_solid_open(i, j, k);
        if (i <= 1 || i >= S.nx - 1 || oc < 0.05f || S.get_solid_open(i - 1, j, k) < 0.05f) {
          S.u[size_t(slot)] = 0.0f;
        }
        if (j <= 1 || j >= S.ny - 1 || oc < 0.05f || S.get_solid_open(i, j - 1, k) < 0.05f) {
          S.v[size_t(slot)] = 0.0f;
        }
        if (k <= 1 || k >= S.nz - 1 || oc < 0.05f || S.get_solid_open(i, j, k - 1) < 0.05f) {
          S.w[size_t(slot)] = 0.0f;
        }
        if (spout_on) {
          float wx = S.desc.domain_min[0] + (float(i) + 0.5f) * dx;
          float wy = S.desc.domain_min[1] + (float(j) + 0.5f) * dx;
          float wz = S.desc.domain_min[2] + float(k) * dx;
          float rx = wx - fp.inflow_pos[0], ry = wy - fp.inflow_pos[1];
          if ((rx * rx + ry * ry) <= r2_spout && std::fabs(wz - fp.inflow_pos[2]) <= 1.5f * dx) {
            S.w[size_t(slot)] = fp.inflow_vel[2];
          }
        }
      }
    }
  }, 1);
}

static void apic_cpu_blur_and_curvature(AngeloApicSim &S)
{
  const int32_t nt = S.active_tiles;
  if (nt <= 0) return;
  const size_t n_cells = size_t(nt) * size_t(kTileCells);

  /* Clamp rho against solid open fraction into c1, then smooth into c1 (3-tap) and c2 (5-tap). */
  angelo_gpu_sim::parallel_for(nt, [&](int32_t t0, int32_t t1) {
    for (int32_t tid = t0; tid < t1; ++tid) {
      int32_t bx0 = S.tile_coords[size_t(tid) * 3 + 0] * kTileSide;
      int32_t by0 = S.tile_coords[size_t(tid) * 3 + 1] * kTileSide;
      int32_t bz0 = S.tile_coords[size_t(tid) * 3 + 2] * kTileSide;
      for (int32_t local = 0; local < kTileCells; ++local) {
        int32_t slot = tid * kTileCells + local;
        int32_t i = bx0 + (local & 7);
        int32_t j = by0 + ((local >> 3) & 7);
        int32_t k = bz0 + ((local >> 6) & 7);
        float oc = S.get_solid_open(i, j, k);
        float r_val = std::min(1.0f, S.rho[size_t(slot)]);
        S.c2[size_t(slot)] = r_val * oc;
      }
    }
  }, 1);

  /* 3D 3-tap normalized filter -> c1 (for crisp free-surface Marching Cubes & ghost-fluid theta). */
  angelo_gpu_sim::parallel_for(nt, [&](int32_t t0, int32_t t1) {
    for (int32_t tid = t0; tid < t1; ++tid) {
      int32_t bx0 = S.tile_coords[size_t(tid) * 3 + 0] * kTileSide;
      int32_t by0 = S.tile_coords[size_t(tid) * 3 + 1] * kTileSide;
      int32_t bz0 = S.tile_coords[size_t(tid) * 3 + 2] * kTileSide;
      for (int32_t local = 0; local < kTileCells; ++local) {
        int32_t slot = tid * kTileCells + local;
        int32_t i = bx0 + (local & 7);
        int32_t j = by0 + ((local >> 3) & 7);
        int32_t k = bz0 + ((local >> 6) & 7);
        float num = 0.0f, den = 0.0f;
        for (int32_t dz = -1; dz <= 1; ++dz) {
          float wz = (dz == 0) ? 0.5f : 0.25f;
          for (int32_t dy = -1; dy <= 1; ++dy) {
            float wy = (dy == 0) ? 0.5f : 0.25f;
            for (int32_t dx = -1; dx <= 1; ++dx) {
              float wx = (dx == 0) ? 0.5f : 0.25f;
              float wt = wx * wy * wz;
              float oc = S.get_solid_open(i + dx, j + dy, k + dz);
              den += wt * oc;
              int32_t ns = S.cell_slot(i + dx, j + dy, k + dz);
              if (ns >= 0) num += wt * S.c2[size_t(ns)];
            }
          }
        }
        float v = (den > 1e-4f) ? clampf(num / den, 0.0f, 1.0f) : 0.0f;
        S.c1[size_t(slot)] = v;
        S.fluid_mask[size_t(slot)] = (v >= 0.5f && S.get_solid_open(i, j, k) > 0.05f) ? 1u : 0u;
      }
    }
  }, 1);

  /* Compute smoothed indicator c2 + color-field curvature kappa only when surface tension is active. */
  if (S.desc.surface_tension <= 1e-7f) {
    std::memset(S.kap2.data(), 0, n_cells * sizeof(float));
    return;
  }

  /* Second blur pass c1 -> c2 for noise-free color-field normals. */
  angelo_gpu_sim::parallel_for(nt, [&](int32_t t0, int32_t t1) {
    for (int32_t tid = t0; tid < t1; ++tid) {
      int32_t bx0 = S.tile_coords[size_t(tid) * 3 + 0] * kTileSide;
      int32_t by0 = S.tile_coords[size_t(tid) * 3 + 1] * kTileSide;
      int32_t bz0 = S.tile_coords[size_t(tid) * 3 + 2] * kTileSide;
      for (int32_t local = 0; local < kTileCells; ++local) {
        int32_t slot = tid * kTileCells + local;
        int32_t i = bx0 + (local & 7);
        int32_t j = by0 + ((local >> 3) & 7);
        int32_t k = bz0 + ((local >> 6) & 7);
        float num = 0.0f, den = 0.0f;
        for (int32_t dz = -1; dz <= 1; ++dz) {
          float wz = (dz == 0) ? 0.5f : 0.25f;
          for (int32_t dy = -1; dy <= 1; ++dy) {
            float wy = (dy == 0) ? 0.5f : 0.25f;
            for (int32_t dx = -1; dx <= 1; ++dx) {
              float wx = (dx == 0) ? 0.5f : 0.25f;
              float wt = wx * wy * wz;
              float oc = S.get_solid_open(i + dx, j + dy, k + dz);
              den += wt * oc;
              int32_t ns = S.cell_slot(i + dx, j + dy, k + dz);
              if (ns >= 0) num += wt * S.c1[size_t(ns)];
            }
          }
        }
        S.c2[size_t(slot)] = (den > 1e-4f) ? clampf(num / den, 0.0f, 1.0f) : 0.0f;
      }
    }
  }, 1);

  /* Color-field mean curvature kappa = -div(grad(c2) / |grad(c2)|), clamped to [-2/dx, 2/dx]. */
  const float inv_2dx = 0.5f / S.desc.dx;
  const float kap_lim = 2.0f / S.desc.dx;
  auto grad_norm = [&](int32_t i, int32_t j, int32_t k, float &nx, float &ny, float &nz) {
    auto gc = [&](int32_t a, int32_t b, int32_t c) -> float {
      int32_t s = S.cell_slot(a, b, c);
      return s >= 0 ? S.c2[size_t(s)] : 0.0f;
    };
    float gx = (gc(i + 1, j, k) - gc(i - 1, j, k)) * inv_2dx;
    float gy = (gc(i, j + 1, k) - gc(i, j - 1, k)) * inv_2dx;
    float gz = (gc(i, j, k + 1) - gc(i, j, k - 1)) * inv_2dx;
    float m = std::sqrt(gx * gx + gy * gy + gz * gz);
    if (m > 0.05f / S.desc.dx) {
      nx = gx / m; ny = gy / m; nz = gz / m;
    }
    else {
      nx = ny = nz = 0.0f;
    }
  };

  angelo_gpu_sim::parallel_for(nt, [&](int32_t t0, int32_t t1) {
    for (int32_t tid = t0; tid < t1; ++tid) {
      int32_t bx0 = S.tile_coords[size_t(tid) * 3 + 0] * kTileSide;
      int32_t by0 = S.tile_coords[size_t(tid) * 3 + 1] * kTileSide;
      int32_t bz0 = S.tile_coords[size_t(tid) * 3 + 2] * kTileSide;
      for (int32_t local = 0; local < kTileCells; ++local) {
        int32_t slot = tid * kTileCells + local;
        float cv = S.c1[size_t(slot)];
        if (cv <= 0.02f || cv >= 0.98f) {
          S.kap[size_t(slot)] = 0.0f;
          continue;
        }
        int32_t i = bx0 + (local & 7);
        int32_t j = by0 + ((local >> 3) & 7);
        int32_t k = bz0 + ((local >> 6) & 7);
        float nxp, nyp, nzp, nxm, nym, nzm;
        grad_norm(i + 1, j, k, nxp, nyp, nzp);
        grad_norm(i - 1, j, k, nxm, nym, nzm);
        float dnx = (nxp - nxm) * inv_2dx;
        grad_norm(i, j + 1, k, nxp, nyp, nzp);
        grad_norm(i, j - 1, k, nxm, nym, nzm);
        float dny = (nyp - nym) * inv_2dx;
        grad_norm(i, j, k + 1, nxp, nyp, nzp);
        grad_norm(i, j, k - 1, nxm, nym, nzm);
        float dnz = (nzp - nzm) * inv_2dx;
        S.kap[size_t(slot)] = clampf(-(dnx + dny + dnz), -kap_lim, kap_lim);
      }
    }
  }, 1);

  /* Smooth curvature over 27 neighbors to suppress grid-axis capillary jitter. */
  angelo_gpu_sim::parallel_for(nt, [&](int32_t t0, int32_t t1) {
    for (int32_t tid = t0; tid < t1; ++tid) {
      int32_t bx0 = S.tile_coords[size_t(tid) * 3 + 0] * kTileSide;
      int32_t by0 = S.tile_coords[size_t(tid) * 3 + 1] * kTileSide;
      int32_t bz0 = S.tile_coords[size_t(tid) * 3 + 2] * kTileSide;
      for (int32_t local = 0; local < kTileCells; ++local) {
        int32_t slot = tid * kTileCells + local;
        int32_t i = bx0 + (local & 7);
        int32_t j = by0 + ((local >> 3) & 7);
        int32_t k = bz0 + ((local >> 6) & 7);
        float sum = 0.0f, wsum = 0.0f;
        for (int32_t dz = -1; dz <= 1; ++dz) {
          for (int32_t dy = -1; dy <= 1; ++dy) {
            for (int32_t dx = -1; dx <= 1; ++dx) {
              int32_t ns = S.cell_slot(i + dx, j + dy, k + dz);
              if (ns >= 0) {
                float cv = S.c1[size_t(ns)];
                if (cv > 0.02f && cv < 0.98f) {
                  float wt = 1.0f - std::fabs(cv - 0.5f) * 1.8f;
                  if (wt > 0.0f) {
                    sum += wt * S.kap[size_t(ns)];
                    wsum += wt;
                  }
                }
              }
            }
          }
        }
        S.kap2[size_t(slot)] = (wsum > 1e-5f) ? (sum / wsum) : S.kap[size_t(slot)];
      }
    }
  }, 1);
}

/* Sparse fine-level matrix-vector product A*x with ghost-fluid free-surface theta. */
static inline void apic_cell_A_row(const AngeloApicSim &S, int32_t i, int32_t j, int32_t k,
                                   int32_t slot, const std::vector<float> &x,
                                   float &diag, float &off_sum)
{
  static constexpr int32_t kOff[6][3] = {{1,0,0},{-1,0,0},{0,1,0},{0,-1,0},{0,0,1},{0,0,-1}};
  const float c_here = S.c1[size_t(slot)];
  diag = 0.0f;
  off_sum = 0.0f;
  for (int32_t m = 0; m < 6; ++m) {
    int32_t ni = i + kOff[m][0], nj = j + kOff[m][1], nk = k + kOff[m][2];
    if (ni <= 0 || nj <= 0 || nk <= 0 || ni >= S.nx - 1 || nj >= S.ny - 1 || nk >= S.nz - 1) {
      continue;
    }
    if (S.get_solid_open(ni, nj, nk) < 0.05f) {
      continue;
    }
    int32_t ns = S.cell_slot(ni, nj, nk);
    if (ns >= 0 && S.fluid_mask[size_t(ns)]) {
      diag += 1.0f;
      off_sum += x[size_t(ns)];
    }
    else {
      float c_nb = (ns >= 0) ? S.c1[size_t(ns)] : 0.0f;
      float theta = clampf((c_here - 0.5f) / std::max(c_here - c_nb, 1e-4f), 0.1f, 1.0f);
      diag += 1.0f / theta;
    }
  }
}

static void apic_cpu_rbgs_fine(AngeloApicSim &S, const std::vector<float> &rhs_in,
                               std::vector<float> &x_io, int32_t sweeps)
{
  const int32_t nt = S.active_tiles;
  for (int32_t sw = 0; sw < sweeps; ++sw) {
    for (int32_t color = 0; color < 2; ++color) {
      angelo_gpu_sim::parallel_for(nt, [&](int32_t t0, int32_t t1) {
        for (int32_t tid = t0; tid < t1; ++tid) {
          int32_t bx0 = S.tile_coords[size_t(tid) * 3 + 0] * kTileSide;
          int32_t by0 = S.tile_coords[size_t(tid) * 3 + 1] * kTileSide;
          int32_t bz0 = S.tile_coords[size_t(tid) * 3 + 2] * kTileSide;
          for (int32_t local = 0; local < kTileCells; ++local) {
            int32_t slot = tid * kTileCells + local;
            if (!S.fluid_mask[size_t(slot)]) continue;
            int32_t i = bx0 + (local & 7);
            int32_t j = by0 + ((local >> 3) & 7);
            int32_t k = bz0 + ((local >> 6) & 7);
            if (((i + j + k) & 1) != color) continue;
            float diag = 0.0f, off = 0.0f;
            apic_cell_A_row(S, i, j, k, slot, x_io, diag, off);
            if (diag > 1e-6f) {
              x_io[size_t(slot)] = (rhs_in[size_t(slot)] + off) / diag;
            }
          }
        }
      }, 1);
    }
  }
}

/* Geometric Multigrid V-Cycle Preconditioner: fine sparse RBGS -> coarse dense hierarchy -> fine RBGS. */
static void apic_cpu_mg_vcycle(AngeloApicSim &S, const std::vector<float> &r_in, std::vector<float> &z_out)
{
  const int32_t nt = S.active_tiles;
  const size_t n_cells = size_t(nt) * size_t(kTileCells);
  std::memset(z_out.data(), 0, n_cells * sizeof(float));

  /* Pre-smooth on fine sparse grid. */
  apic_cpu_rbgs_fine(S, r_in, z_out, 2);

  if (S.mg_levels.empty()) {
    apic_cpu_rbgs_fine(S, r_in, z_out, 2);
    return;
  }

  /* Restrict fine residual onto level 0 coarse dense grid (3D Galerkin factor 0.25 + Neumann solid walls). */
  CoarseLevel &L0 = S.mg_levels[0];
  std::fill(L0.rhs.begin(), L0.rhs.end(), 0.0f);
  std::fill(L0.p.begin(), L0.p.end(), 0.0f);
  std::fill(L0.active.begin(), L0.active.end(), 0u);
  std::fill(L0.solid.begin(), L0.solid.end(), 0u);
  const float sx = float(L0.nx) / float(S.nx);
  const float sy = float(L0.ny) / float(S.ny);
  const float sz = float(L0.nz) / float(S.nz);

  for (int32_t tid = 0; tid < nt; ++tid) {
    int32_t bx0 = S.tile_coords[size_t(tid) * 3 + 0] * kTileSide;
    int32_t by0 = S.tile_coords[size_t(tid) * 3 + 1] * kTileSide;
    int32_t bz0 = S.tile_coords[size_t(tid) * 3 + 2] * kTileSide;
    for (int32_t local = 0; local < kTileCells; ++local) {
      int32_t slot = tid * kTileCells + local;
      int32_t i = bx0 + (local & 7);
      int32_t j = by0 + ((local >> 3) & 7);
      int32_t k = bz0 + ((local >> 6) & 7);
      int32_t ci = clampi(int32_t(float(i) * sx), 0, L0.nx - 1);
      int32_t cj = clampi(int32_t(float(j) * sy), 0, L0.ny - 1);
      int32_t ck = clampi(int32_t(float(k) * sz), 0, L0.nz - 1);
      size_t cidx = (size_t(ck) * size_t(L0.ny) + size_t(cj)) * size_t(L0.nx) + size_t(ci);
      if (!S.fluid_mask[size_t(slot)]) {
        if (S.get_solid_open(i, j, k) < 0.05f) L0.solid[cidx] = 1u;
        continue;
      }
      float diag = 0.0f, off = 0.0f;
      apic_cell_A_row(S, i, j, k, slot, z_out, diag, off);
      float res_f = r_in[size_t(slot)] - (diag * z_out[size_t(slot)] - off);
      L0.rhs[cidx] += res_f * 0.25f;
      L0.active[cidx] = 1u;
    }
  }

  auto rbgs_coarse = [&](CoarseLevel &L, int32_t sweeps) {
    for (int32_t sw = 0; sw < sweeps; ++sw) {
      for (int32_t col = 0; col < 2; ++col) {
        for (int32_t k = 0; k < L.nz; ++k) {
          for (int32_t j = 0; j < L.ny; ++j) {
            for (int32_t i = 0; i < L.nx; ++i) {
              if (((i + j + k) & 1) != col) continue;
              size_t idx = (size_t(k) * size_t(L.ny) + size_t(j)) * size_t(L.nx) + size_t(i);
              if (!L.active[idx]) continue;
              float off = 0.0f;
              float diag = 0.0f;
              auto nb = [&](int32_t ni, int32_t nj, int32_t nk) {
                if (ni < 0 || nj < 0 || nk < 0 || ni >= L.nx || nj >= L.ny || nk >= L.nz) return;
                size_t nidx = (size_t(nk) * size_t(L.ny) + size_t(nj)) * size_t(L.nx) + size_t(ni);
                if (!L.active[nidx] && L.solid[nidx]) return; /* Neumann solid wall */
                diag += 1.0f;
                if (L.active[nidx]) off += L.p[nidx];
              };
              nb(i + 1, j, k); nb(i - 1, j, k);
              nb(i, j + 1, k); nb(i, j - 1, k);
              nb(i, j, k + 1); nb(i, j, k - 1);
              if (diag > 1e-6f) L.p[idx] = (L.rhs[idx] + off) / diag;
            }
          }
        }
      }
    }
  };

  /* Down-sweep through coarse hierarchy. */
  const int32_t n_lvls = int32_t(S.mg_levels.size());
  for (int32_t l = 0; l < n_lvls - 1; ++l) {
    CoarseLevel &Lf = S.mg_levels[size_t(l)];
    CoarseLevel &Lc = S.mg_levels[size_t(l + 1)];
    rbgs_coarse(Lf, 2);
    std::fill(Lc.rhs.begin(), Lc.rhs.end(), 0.0f);
    std::fill(Lc.p.begin(), Lc.p.end(), 0.0f);
    std::fill(Lc.active.begin(), Lc.active.end(), 0u);
    std::fill(Lc.solid.begin(), Lc.solid.end(), 0u);
    for (int32_t k = 0; k < Lf.nz; ++k) {
      for (int32_t j = 0; j < Lf.ny; ++j) {
        for (int32_t i = 0; i < Lf.nx; ++i) {
          size_t idx = (size_t(k) * size_t(Lf.ny) + size_t(j)) * size_t(Lf.nx) + size_t(i);
          int32_t ci = clampi(i / 2, 0, Lc.nx - 1);
          int32_t cj = clampi(j / 2, 0, Lc.ny - 1);
          int32_t ck = clampi(k / 2, 0, Lc.nz - 1);
          size_t cidx = (size_t(ck) * size_t(Lc.ny) + size_t(cj)) * size_t(Lc.nx) + size_t(ci);
          if (!Lf.active[idx]) {
            if (Lf.solid[idx]) Lc.solid[cidx] = 1u;
            continue;
          }
          float off = 0.0f, diag = 0.0f;
          auto nb = [&](int32_t ni, int32_t nj, int32_t nk) {
            if (ni < 0 || nj < 0 || nk < 0 || ni >= Lf.nx || nj >= Lf.ny || nk >= Lf.nz) return;
            size_t nidx = (size_t(nk) * size_t(Lf.ny) + size_t(nj)) * size_t(Lf.nx) + size_t(ni);
            if (!Lf.active[nidx] && Lf.solid[nidx]) return;
            diag += 1.0f;
            if (Lf.active[nidx]) off += Lf.p[nidx];
          };
          nb(i + 1, j, k); nb(i - 1, j, k);
          nb(i, j + 1, k); nb(i, j - 1, k);
          nb(i, j, k + 1); nb(i, j, k - 1);
          float res = Lf.rhs[idx] - (diag * Lf.p[idx] - off);
          Lc.rhs[cidx] += res * 0.25f;
          Lc.active[cidx] = 1u;
        }
      }
    }
  }

  /* Coarsest level solve. */
  rbgs_coarse(S.mg_levels[size_t(n_lvls - 1)], 12);

  /* Up-sweep prolongation. */
  for (int32_t l = n_lvls - 2; l >= 0; --l) {
    CoarseLevel &Lf = S.mg_levels[size_t(l)];
    const CoarseLevel &Lc = S.mg_levels[size_t(l + 1)];
    for (int32_t k = 0; k < Lf.nz; ++k) {
      int32_t ck = clampi(k / 2, 0, Lc.nz - 1);
      for (int32_t j = 0; j < Lf.ny; ++j) {
        int32_t cj = clampi(j / 2, 0, Lc.ny - 1);
        for (int32_t i = 0; i < Lf.nx; ++i) {
          size_t idx = (size_t(k) * size_t(Lf.ny) + size_t(j)) * size_t(Lf.nx) + size_t(i);
          if (!Lf.active[idx]) continue;
          int32_t ci = clampi(i / 2, 0, Lc.nx - 1);
          Lf.p[idx] += Lc.p[(size_t(ck) * size_t(Lc.ny) + size_t(cj)) * size_t(Lc.nx) + size_t(ci)];
        }
      }
    }
    rbgs_coarse(Lf, 2);
  }

  /* Prolongate level 0 correction back to fine sparse grid & post-smooth. */
  angelo_gpu_sim::parallel_for(nt, [&](int32_t t0, int32_t t1) {
    for (int32_t tid = t0; tid < t1; ++tid) {
      int32_t bx0 = S.tile_coords[size_t(tid) * 3 + 0] * kTileSide;
      int32_t by0 = S.tile_coords[size_t(tid) * 3 + 1] * kTileSide;
      int32_t bz0 = S.tile_coords[size_t(tid) * 3 + 2] * kTileSide;
      for (int32_t local = 0; local < kTileCells; ++local) {
        int32_t slot = tid * kTileCells + local;
        if (!S.fluid_mask[size_t(slot)]) continue;
        int32_t i = bx0 + (local & 7);
        int32_t j = by0 + ((local >> 3) & 7);
        int32_t k = bz0 + ((local >> 6) & 7);
        int32_t ci = clampi(int32_t(float(i) * sx), 0, L0.nx - 1);
        int32_t cj = clampi(int32_t(float(j) * sy), 0, L0.ny - 1);
        int32_t ck = clampi(int32_t(float(k) * sz), 0, L0.nz - 1);
        z_out[size_t(slot)] += L0.p[(size_t(ck) * size_t(L0.ny) + size_t(cj)) * size_t(L0.nx) + size_t(ci)];
      }
    }
  }, 1);

  apic_cpu_rbgs_fine(S, r_in, z_out, 2);
}

static int32_t apic_cpu_solve_pressure_mgpcg(AngeloApicSim &S, float dt, float &out_max_div, bool &out_converged)
{
  const int32_t nt = S.active_tiles;
  if (nt <= 0) {
    out_max_div = 0.0f;
    out_converged = true;
    return 0;
  }
  const size_t n_cells = size_t(nt) * size_t(kTileCells);
  const float dx = S.desc.dx;
  const float inv_dx = 1.0f / dx;
  const float sigma_coeff = (S.desc.surface_tension > 1e-7f)
                                ? (S.desc.surface_tension / std::max(1.0f, S.desc.rest_density)) *
                                      (dt * inv_dx * inv_dx)
                                : 0.0f;
  const float vol_k = clampf(S.desc.volume_correction, 0.0f, 0.25f);

  /* Build coupled pressure + capillary RHS: A * p_scaled = rhs, where p_scaled = p * dt / (rho * dx^2). */
  angelo_gpu_sim::parallel_for(nt, [&](int32_t t0, int32_t t1) {
    static constexpr int32_t kOff[6][3] = {{1,0,0},{-1,0,0},{0,1,0},{0,-1,0},{0,0,1},{0,0,-1}};
    for (int32_t tid = t0; tid < t1; ++tid) {
      int32_t bx0 = S.tile_coords[size_t(tid) * 3 + 0] * kTileSide;
      int32_t by0 = S.tile_coords[size_t(tid) * 3 + 1] * kTileSide;
      int32_t bz0 = S.tile_coords[size_t(tid) * 3 + 2] * kTileSide;
      for (int32_t local = 0; local < kTileCells; ++local) {
        int32_t slot = tid * kTileCells + local;
        S.p[size_t(slot)] = 0.0f;
        if (!S.fluid_mask[size_t(slot)]) {
          S.rhs[size_t(slot)] = 0.0f;
          continue;
        }
        int32_t i = bx0 + (local & 7);
        int32_t j = by0 + ((local >> 3) & 7);
        int32_t k = bz0 + ((local >> 6) & 7);
        int32_t sxp = S.cell_slot(i + 1, j, k);
        int32_t syp = S.cell_slot(i, j + 1, k);
        int32_t szp = S.cell_slot(i, j, k + 1);
        float up = (sxp >= 0) ? S.u[size_t(sxp)] : 0.0f;
        float vp = (syp >= 0) ? S.v[size_t(syp)] : 0.0f;
        float wp = (szp >= 0) ? S.w[size_t(szp)] : 0.0f;
        float div = (up - S.u[size_t(slot)]) + (vp - S.v[size_t(slot)]) + (wp - S.w[size_t(slot)]);
        float b = -div * inv_dx;
        if (vol_k > 1e-6f) {
          float oc = S.get_solid_open(i, j, k);
          float excess = clampf(S.rho[size_t(slot)] - oc, -0.35f, 0.35f);
          b += vol_k * excess * inv_dx * (dx / std::max(1e-5f, dt));
        }
        /* Ghost-fluid free-surface capillary pressure jump sigma * kappa across air faces. */
        if (sigma_coeff > 0.0f) {
          const float c_here = S.c1[size_t(slot)];
          const float k_here = S.kap2[size_t(slot)];
          for (int32_t m = 0; m < 6; ++m) {
            int32_t ni = i + kOff[m][0], nj = j + kOff[m][1], nk = k + kOff[m][2];
            if (ni <= 0 || nj <= 0 || nk <= 0 || ni >= S.nx - 1 || nj >= S.ny - 1 || nk >= S.nz - 1) continue;
            if (S.get_solid_open(ni, nj, nk) < 0.05f) continue;
            int32_t ns = S.cell_slot(ni, nj, nk);
            if (ns >= 0 && S.fluid_mask[size_t(ns)]) continue;
            float c_nb = (ns >= 0) ? S.c1[size_t(ns)] : 0.0f;
            float theta = clampf((c_here - 0.5f) / std::max(c_here - c_nb, 1e-4f), 0.1f, 1.0f);
            float k_nb = (ns >= 0) ? S.kap2[size_t(ns)] : k_here;
            float k_face = k_here + theta * (k_nb - k_here);
            b += sigma_coeff * k_face / theta;
          }
        }
        S.rhs[size_t(slot)] = b;
      }
    }
  }, 1);

  /* r = rhs; z = M^-1 r; d = z */
  std::memcpy(S.r.data(), S.rhs.data(), n_cells * sizeof(float));
  double r_inf0 = 0.0;
  for (size_t idx = 0; idx < n_cells; ++idx) {
    if (S.fluid_mask[idx]) {
      r_inf0 = std::max(r_inf0, std::fabs(double(S.r[idx])));
    }
  }
  if (r_inf0 < 1e-9) {
    out_max_div = 0.0f;
    out_converged = true;
    return 0;
  }

  apic_cpu_mg_vcycle(S, S.r, S.z);
  std::memcpy(S.d.data(), S.z.data(), n_cells * sizeof(float));
  double rz = 0.0;
  for (size_t idx = 0; idx < n_cells; ++idx) {
    if (S.fluid_mask[idx]) rz += double(S.r[idx]) * double(S.z[idx]);
  }

  const int32_t max_it = clampi(S.desc.mgpcg_max_iters, 4, 100);
  const double tol = std::max(1e-7, double(S.desc.mgpcg_tol)) * r_inf0;
  int32_t iters_used = 0;
  bool converged = false;

  for (int32_t it = 0; it < max_it; ++it) {
    ++iters_used;
    /* Ap = A * d */
    angelo_gpu_sim::parallel_for(nt, [&](int32_t t0, int32_t t1) {
      for (int32_t tid = t0; tid < t1; ++tid) {
        int32_t bx0 = S.tile_coords[size_t(tid) * 3 + 0] * kTileSide;
        int32_t by0 = S.tile_coords[size_t(tid) * 3 + 1] * kTileSide;
        int32_t bz0 = S.tile_coords[size_t(tid) * 3 + 2] * kTileSide;
        for (int32_t local = 0; local < kTileCells; ++local) {
          int32_t slot = tid * kTileCells + local;
          if (!S.fluid_mask[size_t(slot)]) {
            S.Ap[size_t(slot)] = 0.0f;
            continue;
          }
          int32_t i = bx0 + (local & 7);
          int32_t j = by0 + ((local >> 3) & 7);
          int32_t k = bz0 + ((local >> 6) & 7);
          float diag = 0.0f, off = 0.0f;
          apic_cell_A_row(S, i, j, k, slot, S.d, diag, off);
          S.Ap[size_t(slot)] = diag * S.d[size_t(slot)] - off;
        }
      }
    }, 1);

    double dAp = 0.0;
    for (size_t idx = 0; idx < n_cells; ++idx) {
      if (S.fluid_mask[idx]) dAp += double(S.d[idx]) * double(S.Ap[idx]);
    }
    if (dAp <= 1e-20 || !std::isfinite(dAp)) break;
    const float alpha = float(rz / dAp);
    if (!std::isfinite(alpha)) break;
    double r_inf = 0.0;
    for (size_t idx = 0; idx < n_cells; ++idx) {
      if (S.fluid_mask[idx]) {
        S.p[idx] += alpha * S.d[idx];
        S.r[idx] -= alpha * S.Ap[idx];
        r_inf = std::max(r_inf, std::fabs(double(S.r[idx])));
      }
    }
    if (r_inf <= tol) { converged = true; break; }
    apic_cpu_mg_vcycle(S, S.r, S.z);
    double rz_new = 0.0;
    for (size_t idx = 0; idx < n_cells; ++idx) {
      if (S.fluid_mask[idx]) rz_new += double(S.r[idx]) * double(S.z[idx]);
    }
    if (std::fabs(rz) <= 1e-24 || !std::isfinite(rz_new)) break;
    const float beta = float(rz_new / rz);
    if (!std::isfinite(beta)) break;
    rz = rz_new;
    for (size_t idx = 0; idx < n_cells; ++idx) {
      if (S.fluid_mask[idx]) {
        S.d[idx] = S.z[idx] + beta * S.d[idx];
      }
    }
  }
  out_converged = converged;

  /* Project velocities u -= dx * grad(p_scaled) including ghost-fluid capillary jump on air faces. */
  angelo_gpu_sim::parallel_for(nt, [&](int32_t t0, int32_t t1) {
    for (int32_t tid = t0; tid < t1; ++tid) {
      int32_t bx0 = S.tile_coords[size_t(tid) * 3 + 0] * kTileSide;
      int32_t by0 = S.tile_coords[size_t(tid) * 3 + 1] * kTileSide;
      int32_t bz0 = S.tile_coords[size_t(tid) * 3 + 2] * kTileSide;
      for (int32_t local = 0; local < kTileCells; ++local) {
        int32_t slot = tid * kTileCells + local;
        int32_t i = bx0 + (local & 7);
        int32_t j = by0 + ((local >> 3) & 7);
        int32_t k = bz0 + ((local >> 6) & 7);
        const bool fl_c = (S.fluid_mask[size_t(slot)] != 0u);
        const float oc = S.get_solid_open(i, j, k);

        auto proj_face = [&](int32_t pi, int32_t pj, int32_t pk,
                             std::vector<float> &vel_f, const std::vector<float> &weight_f,
                             std::vector<uint8_t> &valid_f) {
          if (oc < 0.05f || S.get_solid_open(pi, pj, pk) < 0.05f) {
            vel_f[size_t(slot)] = 0.0f;
            valid_f[size_t(slot)] = 0u;
            return;
          }
          int32_t ps = S.cell_slot(pi, pj, pk);
          bool fl_p = (ps >= 0 && S.fluid_mask[size_t(ps)] != 0u);
          if (!fl_c && !fl_p) {
            /* Preserve ballistic velocity on airborne droplets / thin falling pour streams! */
            valid_f[size_t(slot)] = (weight_f[size_t(slot)] > 1e-6f) ? 1u : 0u;
            return;
          }
          float p_hi = fl_c ? S.p[size_t(slot)] : 0.0f;
          float p_lo = fl_p ? S.p[size_t(ps)] : 0.0f;
          float grad = p_hi - p_lo;
          if (fl_c != fl_p) {
            float c_fl = fl_c ? S.c1[size_t(slot)] : S.c1[size_t(ps)];
            float c_ar = fl_c ? (ps >= 0 ? S.c1[size_t(ps)] : 0.0f) : S.c1[size_t(slot)];
            float theta = clampf((c_fl - 0.5f) / std::max(c_fl - c_ar, 1e-4f), 0.1f, 1.0f);
            float kap_jump = 0.0f;
            if (sigma_coeff > 0.0f) {
              float k_fl = fl_c ? S.kap2[size_t(slot)] : S.kap2[size_t(ps)];
              float k_ar = fl_c ? (ps >= 0 ? S.kap2[size_t(ps)] : k_fl) : S.kap2[size_t(slot)];
              kap_jump = sigma_coeff * (k_fl + theta * (k_ar - k_fl));
            }
            grad = fl_c ? ((p_hi - kap_jump) / theta) : (-(p_lo - kap_jump) / theta);
          }
          vel_f[size_t(slot)] -= dx * grad;
          valid_f[size_t(slot)] = 1u;
        };

        proj_face(i - 1, j, k, S.u, S.u_w, S.face_valid_u);
        proj_face(i, j - 1, k, S.v, S.v_w, S.face_valid_v);
        proj_face(i, j, k - 1, S.w, S.w_w, S.face_valid_w);
      }
    }
  }, 1);

  /* Measure post-projection peak divergence on interior fluid cells. */
  float max_d = 0.0f;
  for (int32_t tid = 0; tid < nt; ++tid) {
    int32_t bx0 = S.tile_coords[size_t(tid) * 3 + 0] * kTileSide;
    int32_t by0 = S.tile_coords[size_t(tid) * 3 + 1] * kTileSide;
    int32_t bz0 = S.tile_coords[size_t(tid) * 3 + 2] * kTileSide;
    for (int32_t local = 0; local < kTileCells; ++local) {
      int32_t slot = tid * kTileCells + local;
      if (!S.fluid_mask[size_t(slot)]) continue;
      int32_t i = bx0 + (local & 7);
      int32_t j = by0 + ((local >> 3) & 7);
      int32_t k = bz0 + ((local >> 6) & 7);
      int32_t sxp = S.cell_slot(i + 1, j, k);
      int32_t syp = S.cell_slot(i, j + 1, k);
      int32_t szp = S.cell_slot(i, j, k + 1);
      if (sxp < 0 || syp < 0 || szp < 0) continue;
      if (!S.fluid_mask[size_t(sxp)] || !S.fluid_mask[size_t(syp)] || !S.fluid_mask[size_t(szp)]) continue;
      float div = std::fabs((S.u[size_t(sxp)] - S.u[size_t(slot)]) +
                            (S.v[size_t(syp)] - S.v[size_t(slot)]) +
                            (S.w[size_t(szp)] - S.w[size_t(slot)])) * inv_dx;
      if (div > max_d) max_d = div;
    }
  }
  out_max_div = max_d;
  return iters_used;
}

static void apic_cpu_g2p_and_advect(AngeloApicSim &S, float dt, float &out_max_speed,
                                    float &out_pool_z, int32_t &out_collider_hits)
{
  const float dx = S.desc.dx;
  const float inv_dx = 1.0f / dx;
  const float bmin_x = S.desc.domain_min[0] + dx * 1.5f;
  const float bmin_y = S.desc.domain_min[1] + dx * 1.5f;
  const float bmin_z = S.desc.domain_min[2] + dx * 1.5f;
  const float bmax_x = S.desc.domain_max[0] - dx * 1.5f;
  const float bmax_y = S.desc.domain_max[1] - dx * 1.5f;
  const float bmax_z = S.desc.domain_max[2] - dx * 1.5f;
  std::atomic<int32_t> hit_counter{0};

  auto sample_face = [&](const std::vector<float> &field, float gx, float gy, float gz,
                         float &val, float &dval_dx, float &dval_dy, float &dval_dz) {
    int32_t i0 = int32_t(std::floor(gx));
    int32_t j0 = int32_t(std::floor(gy));
    int32_t k0 = int32_t(std::floor(gz));
    float fx = gx - float(i0), fy = gy - float(j0), fz = gz - float(k0);
    float wx[2] = {1.0f - fx, fx}, dwx[2] = {-inv_dx, inv_dx};
    float wy[2] = {1.0f - fy, fy}, dwy[2] = {-inv_dx, inv_dx};
    float wz[2] = {1.0f - fz, fz}, dwz[2] = {-inv_dx, inv_dx};
    val = dval_dx = dval_dy = dval_dz = 0.0f;
    for (int32_t dk = 0; dk < 2; ++dk) {
      for (int32_t dj = 0; dj < 2; ++dj) {
        for (int32_t di = 0; di < 2; ++di) {
          int32_t s = S.cell_slot(i0 + di, j0 + dj, k0 + dk);
          float q = (s >= 0) ? field[size_t(s)] : 0.0f;
          val += wx[di] * wy[dj] * wz[dk] * q;
          dval_dx += dwx[di] * wy[dj] * wz[dk] * q;
          dval_dy += wx[di] * dwy[dj] * wz[dk] * q;
          dval_dz += wx[di] * wy[dj] * dwz[dk] * q;
        }
      }
    }
  };

  auto sample_vel_only = [&](float wx, float wy, float wz, float &vx, float &vy, float &vz) {
    float px_c = (wx - S.desc.domain_min[0]) * inv_dx;
    float py_c = (wy - S.desc.domain_min[1]) * inv_dx;
    float pz_c = (wz - S.desc.domain_min[2]) * inv_dx;
    float dummy1, dummy2, dummy3;
    sample_face(S.u, px_c, py_c - 0.5f, pz_c - 0.5f, vx, dummy1, dummy2, dummy3);
    sample_face(S.v, px_c - 0.5f, py_c, pz_c - 0.5f, vy, dummy1, dummy2, dummy3);
    sample_face(S.w, px_c - 0.5f, py_c - 0.5f, pz_c, vz, dummy1, dummy2, dummy3);
  };

  angelo_gpu_sim::parallel_for(S.count, [&](int32_t p0, int32_t p1) {
    for (int32_t p = p0; p < p1; ++p) {
      float wx = S.pos[size_t(p) * 3 + 0];
      float wy = S.pos[size_t(p) * 3 + 1];
      float wz = S.pos[size_t(p) * 3 + 2];
      float px_c = (wx - S.desc.domain_min[0]) * inv_dx;
      float py_c = (wy - S.desc.domain_min[1]) * inv_dx;
      float pz_c = (wz - S.desc.domain_min[2]) * inv_dx;

      float vx, vy, vz;
      float *Cp = &S.C[size_t(p) * 9];
      sample_face(S.u, px_c, py_c - 0.5f, pz_c - 0.5f, vx, Cp[0], Cp[1], Cp[2]);
      sample_face(S.v, px_c - 0.5f, py_c, pz_c - 0.5f, vy, Cp[3], Cp[4], Cp[5]);
      sample_face(S.w, px_c - 0.5f, py_c - 0.5f, pz_c, vz, Cp[6], Cp[7], Cp[8]);

      /* RK2 midpoint advection. */
      float mx = wx + 0.5f * dt * vx;
      float my = wy + 0.5f * dt * vy;
      float mz = wz + 0.5f * dt * vz;
      float mvx, mvy, mvz;
      sample_vel_only(mx, my, mz, mvx, mvy, mvz);
      wx += dt * mvx;
      wy += dt * mvy;
      wz += dt * mvz;

      /* Collider SDF push-out + normal velocity kill. */
      if (S.has_solid) {
        float nx, ny, nz;
        float phi = S.sample_solid_phi(wx, wy, wz, nx, ny, nz);
        const float pad = 0.35f * dx;
        if (phi < pad) {
          hit_counter.fetch_add(1, std::memory_order_relaxed);
          float push = pad - phi;
          wx += nx * push;
          wy += ny * push;
          wz += nz * push;
          float vn = vx * nx + vy * ny + vz * nz;
          if (vn < 0.0f) {
            vx -= vn * nx;
            vy -= vn * ny;
            vz -= vn * nz;
          }
          /* Mild wall tangential damping. */
          vx *= 0.96f; vy *= 0.96f; vz *= 0.96f;
        }
      }

      /* NaN/Inf sanitization guard + domain bounds wall enforcement. */
      if (!std::isfinite(wx) || !std::isfinite(wy) || !std::isfinite(wz)) {
        wx = 0.5f * (bmin_x + bmax_x);
        wy = 0.5f * (bmin_y + bmax_y);
        wz = bmin_z;
        vx = vy = vz = 0.0f;
        std::memset(Cp, 0, 9u * sizeof(float));
      }
      if (!std::isfinite(vx) || !std::isfinite(vy) || !std::isfinite(vz)) {
        vx = vy = vz = 0.0f;
        std::memset(Cp, 0, 9u * sizeof(float));
      }
      for (int ci_m = 0; ci_m < 9; ++ci_m) {
        if (!std::isfinite(Cp[ci_m])) Cp[ci_m] = 0.0f;
      }
      if (wx < bmin_x) { wx = bmin_x; if (vx < 0.0f) vx = 0.0f; }
      if (wx > bmax_x) { wx = bmax_x; if (vx > 0.0f) vx = 0.0f; }
      if (wy < bmin_y) { wy = bmin_y; if (vy < 0.0f) vy = 0.0f; }
      if (wy > bmax_y) { wy = bmax_y; if (vy > 0.0f) vy = 0.0f; }
      if (wz < bmin_z) { wz = bmin_z; if (vz < 0.0f) vz = 0.0f; }
      if (wz > bmax_z) { wz = bmax_z; if (vz > 0.0f) vz = 0.0f; }

      S.pos[size_t(p) * 3 + 0] = wx;
      S.pos[size_t(p) * 3 + 1] = wy;
      S.pos[size_t(p) * 3 + 2] = wz;
      S.vel[size_t(p) * 3 + 0] = vx;
      S.vel[size_t(p) * 3 + 1] = vy;
      S.vel[size_t(p) * 3 + 2] = vz;
    }
  }, 64);
  out_collider_hits += hit_counter.load(std::memory_order_relaxed);

  /* Optional stray isolated mist culling on periodic cadence (recycles volume to volume_debt). */
  if (S.desc.mist_cull_thresh > 1e-4f && S.desc.sort_interval > 0 &&
      (S.step_counter % S.desc.sort_interval) == 0 && S.count > 64)
  {
    const double vp = (double(dx) * double(dx) * double(dx)) / double(std::max(1, S.desc.particles_per_cell));
    int32_t write_idx = 0;
    int32_t culled = 0;
    for (int32_t p = 0; p < S.count; ++p) {
      int32_t ci = clampi(int32_t(std::floor((S.pos[size_t(p) * 3 + 0] - S.desc.domain_min[0]) * inv_dx)), 0, S.nx - 1);
      int32_t cj = clampi(int32_t(std::floor((S.pos[size_t(p) * 3 + 1] - S.desc.domain_min[1]) * inv_dx)), 0, S.ny - 1);
      int32_t ck = clampi(int32_t(std::floor((S.pos[size_t(p) * 3 + 2] - S.desc.domain_min[2]) * inv_dx)), 0, S.nz - 1);
      int32_t slot = S.cell_slot(ci, cj, ck);
      bool keep = (slot < 0) || (S.c1[size_t(slot)] >= S.desc.mist_cull_thresh) ||
                  (S.pos[size_t(p) * 3 + 2] > S.pool_level_z + dx * 4.0f);
      if (keep) {
        if (write_idx != p) {
          std::memcpy(&S.pos[size_t(write_idx) * 3], &S.pos[size_t(p) * 3], 3u * sizeof(float));
          std::memcpy(&S.vel[size_t(write_idx) * 3], &S.vel[size_t(p) * 3], 3u * sizeof(float));
          std::memcpy(&S.C[size_t(write_idx) * 9], &S.C[size_t(p) * 9], 9u * sizeof(float));
          S.age[size_t(write_idx)] = S.age[size_t(p)];
        }
        ++write_idx;
      }
      else {
        ++culled;
      }
    }
    S.count = write_idx;
    if (S.desc.emitter_mode == ANGELO_APIC_EMITTER_POUR_STREAM) {
      S.volume_debt += double(culled) * vp;
    }
  }

  /* Compute peak speed & estimate resting pool height (90th percentile of slow settled particles). */
  float max_s2 = 0.0f;
  std::vector<float> slow_z;
  slow_z.reserve(size_t(std::min(S.count, 4096)));
  const int32_t stride = std::max(1, S.count / 4096);
  const float z_cap = (S.desc.emitter_mode == ANGELO_APIC_EMITTER_POUR_STREAM)
                          ? (S.desc.domain_min[2] + 0.78f * (S.desc.domain_max[2] - S.desc.domain_min[2]))
                          : (S.desc.domain_max[2] + 1.0f);
  for (int32_t p = 0; p < S.count; ++p) {
    float vx = S.vel[size_t(p) * 3 + 0];
    float vy = S.vel[size_t(p) * 3 + 1];
    float vz = S.vel[size_t(p) * 3 + 2];
    float pz = S.pos[size_t(p) * 3 + 2];
    float s2 = vx * vx + vy * vy + vz * vz;
    if (s2 > max_s2) max_s2 = s2;
    if ((p % stride) == 0 && std::fabs(vz) < 0.30f && pz <= z_cap) {
      slow_z.push_back(pz);
    }
  }
  out_max_speed = std::sqrt(max_s2);
  if (slow_z.size() >= 8u) {
    size_t k90 = (slow_z.size() * 90u) / 100u;
    std::nth_element(slow_z.begin(), slow_z.begin() + ptrdiff_t(k90), slow_z.end());
    out_pool_z = slow_z[k90];
    S.pool_valid = true;
  }
  else {
    out_pool_z = S.desc.domain_min[2];
    S.pool_valid = false;
  }
  S.pool_level_z = out_pool_z;
}

static int32_t apic_cpu_step_frame(AngeloApicSim &S, const AngeloApicFrameParams &fp,
                                   AngeloApicFrameStats &st)
{
  if (!S.ensure_cpu_buffers()) {
    return ANGELO_APIC_ERR_DEVICE_FAIL;
  }
  const float dx = S.desc.dx;
  const float g_mag = std::sqrt(S.desc.gravity[0] * S.desc.gravity[0] +
                                S.desc.gravity[1] * S.desc.gravity[1] +
                                S.desc.gravity[2] * S.desc.gravity[2]);
  const float dt_cap = (S.desc.surface_tension > 1e-7f)
                           ? S.desc.capillary_cfl *
                                 std::sqrt((std::max(1.0f, S.desc.rest_density) * dx * dx * dx) /
                                           (2.0f * kPi * S.desc.surface_tension))
                           : fp.frame_dt;
  const float max_nu = std::max(S.desc.kinematic_viscosity, S.desc.foam_viscosity);
  const float dt_visc = (max_nu > 1e-9f) ? ((dx * dx) / (7.0f * max_nu)) : fp.frame_dt;
  const int32_t max_sub = clampi(fp.max_substeps > 0 ? fp.max_substeps : 64, 1, 256);

  float remain = std::max(1e-5f, fp.frame_dt);
  float t_now = fp.sim_time;
  const float inflow_spd = std::sqrt(fp.inflow_vel[0] * fp.inflow_vel[0] +
                                     fp.inflow_vel[1] * fp.inflow_vel[1] +
                                     fp.inflow_vel[2] * fp.inflow_vel[2]);
  float v_est = std::max({0.25f, inflow_spd, S.last_max_speed});
  int32_t substeps = 0;
  int32_t mg_sum = 0;
  int32_t total_hits = 0;
  bool all_converged = true;
  float last_div = 0.0f;
  float last_speed = 0.0f;
  float last_pool_z = S.pool_level_z;

  while (remain > 1e-7f && substeps < max_sub) {
    float dt_cfl = S.desc.cfl * dx / (v_est + std::sqrt(std::max(1e-3f, g_mag) * dx));
    float dt = std::min({remain, dt_cfl, dt_cap, dt_visc});
    /* Guarantee progress within max_substeps budget. */
    float min_sub_dt = remain / float(max_sub - substeps);
    if (dt < min_sub_dt) dt = min_sub_dt;

    apic_cpu_emit(S, fp, dt, t_now);

    if (S.count == 0) {
      remain -= dt;
      t_now += dt;
      ++substeps;
      continue;
    }

    const int32_t rint = std::max(1, S.desc.retile_interval);
    if (S.active_tiles == 0 || (S.step_counter % rint) == 0) {
      if (!apic_cpu_retile(S, &fp)) {
        st.backend_used = ANGELO_GPUSIM_BACKEND_CPU;
        st.particle_count = S.count;
        st.active_tiles = S.active_tiles;
        st.tiles_required = S.last_tiles_required;
        st.grid_dims[0] = S.nx; st.grid_dims[1] = S.ny; st.grid_dims[2] = S.nz;
        return ANGELO_APIC_ERR_TILE_OVERFLOW;
      }
    }
    if (S.active_tiles == 0) {
      remain -= dt;
      t_now += dt;
      ++substeps;
      continue;
    }

    apic_cpu_p2g(S);

    /* Normalize P2G velocities + apply gravity, moving-container accel, foam cushion & viscosity. */
    const int32_t nt = S.active_tiles;
    const size_t n_cells = size_t(nt) * size_t(kTileCells);
    const float gx = S.desc.gravity[0] - fp.container_accel[0];
    const float gy = S.desc.gravity[1] - fp.container_accel[1];
    const float gz = S.desc.gravity[2] - fp.container_accel[2];
    const float foam_r = clampf(fp.foam_ramp, 0.0f, 1.0f);
    const float foam_reach = std::max(dx, S.desc.foam_reach_m);

    angelo_gpu_sim::parallel_for(nt, [&](int32_t t0, int32_t t1) {
      for (int32_t tid = t0; tid < t1; ++tid) {
        int32_t bz0 = S.tile_coords[size_t(tid) * 3 + 2] * kTileSide;
        for (int32_t local = 0; local < kTileCells; ++local) {
          int32_t slot = tid * kTileCells + local;
          int32_t k = bz0 + ((local >> 6) & 7);
          float wz = S.desc.domain_min[2] + (float(k) + 0.5f) * dx;
          float in_pool = foam_r * smoothstepf(S.pool_level_z + foam_reach, S.pool_level_z - foam_reach * 0.5f, wz);

          if (S.u_w[size_t(slot)] > 1e-6f) {
            float val = S.u[size_t(slot)] / S.u_w[size_t(slot)] + dt * gx;
            if (in_pool > 1e-4f && (S.desc.foam_drag_linear > 0.0f || S.desc.foam_drag_quad > 0.0f)) {
              float damp = 1.0f / (1.0f + dt * in_pool * (S.desc.foam_drag_linear + S.desc.foam_drag_quad * std::fabs(val)));
              val *= damp;
            }
            S.u[size_t(slot)] = val;
            S.face_valid_u[size_t(slot)] = 1u;
          }
          else {
            S.u[size_t(slot)] = 0.0f;
            S.face_valid_u[size_t(slot)] = 0u;
          }
          if (S.v_w[size_t(slot)] > 1e-6f) {
            float val = S.v[size_t(slot)] / S.v_w[size_t(slot)] + dt * gy;
            if (in_pool > 1e-4f && (S.desc.foam_drag_linear > 0.0f || S.desc.foam_drag_quad > 0.0f)) {
              float damp = 1.0f / (1.0f + dt * in_pool * (S.desc.foam_drag_linear + S.desc.foam_drag_quad * std::fabs(val)));
              val *= damp;
            }
            S.v[size_t(slot)] = val;
            S.face_valid_v[size_t(slot)] = 1u;
          }
          else {
            S.v[size_t(slot)] = 0.0f;
            S.face_valid_v[size_t(slot)] = 0u;
          }
          if (S.w_w[size_t(slot)] > 1e-6f) {
            float val = S.w[size_t(slot)] / S.w_w[size_t(slot)] + dt * gz;
            if (in_pool > 1e-4f && (S.desc.foam_drag_linear > 0.0f || S.desc.foam_drag_quad > 0.0f)) {
              float damp = 1.0f / (1.0f + dt * in_pool * (S.desc.foam_drag_linear + S.desc.foam_drag_quad * std::fabs(val)));
              val *= damp;
            }
            S.w[size_t(slot)] = val;
            S.face_valid_w[size_t(slot)] = 1u;
          }
          else {
            S.w[size_t(slot)] = 0.0f;
            S.face_valid_w[size_t(slot)] = 0u;
          }
          if (S.rho[size_t(slot)] > 1e-6f) {
            S.age_grid[size_t(slot)] /= S.rho[size_t(slot)];
          }
        }
      }
    }, 1);

    /* Explicit 6-neighbor Laplacian kinematic viscosity (stream -> pool ramp). */
    if (max_nu > 1e-8f) {
      std::memcpy(S.u2.data(), S.u.data(), n_cells * sizeof(float));
      std::memcpy(S.v2.data(), S.v.data(), n_cells * sizeof(float));
      std::memcpy(S.w2.data(), S.w.data(), n_cells * sizeof(float));
      const float inv_dx2 = 1.0f / (dx * dx);
      angelo_gpu_sim::parallel_for(nt, [&](int32_t t0, int32_t t1) {
        static constexpr int32_t kOff[6][3] = {{1,0,0},{-1,0,0},{0,1,0},{0,-1,0},{0,0,1},{0,0,-1}};
        for (int32_t tid = t0; tid < t1; ++tid) {
          int32_t bx0 = S.tile_coords[size_t(tid) * 3 + 0] * kTileSide;
          int32_t by0 = S.tile_coords[size_t(tid) * 3 + 1] * kTileSide;
          int32_t bz0 = S.tile_coords[size_t(tid) * 3 + 2] * kTileSide;
          for (int32_t local = 0; local < kTileCells; ++local) {
            int32_t slot = tid * kTileCells + local;
            int32_t i = bx0 + (local & 7);
            int32_t j = by0 + ((local >> 3) & 7);
            int32_t k = bz0 + ((local >> 6) & 7);
            float wz = S.desc.domain_min[2] + (float(k) + 0.5f) * dx;
            float in_pool = foam_r * smoothstepf(S.pool_level_z + foam_reach, S.pool_level_z - foam_reach * 0.5f, wz);
            float nu = S.desc.kinematic_viscosity + in_pool * (S.desc.foam_viscosity - S.desc.kinematic_viscosity);
            float coeff = clampf(nu * dt * inv_dx2, 0.0f, 0.14f);
            auto diff_axis = [&](const std::vector<float> &src, const std::vector<uint8_t> &val, std::vector<float> &dst) {
              if (!val[size_t(slot)]) return;
              float vc = src[size_t(slot)];
              float lap = 0.0f;
              for (int32_t m = 0; m < 6; ++m) {
                int32_t ns = S.cell_slot(i + kOff[m][0], j + kOff[m][1], k + kOff[m][2]);
                if (ns >= 0 && val[size_t(ns)]) lap += (src[size_t(ns)] - vc);
              }
              dst[size_t(slot)] = vc + coeff * lap;
            };
            diff_axis(S.u, S.face_valid_u, S.u2);
            diff_axis(S.v, S.face_valid_v, S.v2);
            diff_axis(S.w, S.face_valid_w, S.w2);
          }
        }
      }, 1);
      S.u.swap(S.u2); S.v.swap(S.v2); S.w.swap(S.w2);
    }

    apic_cpu_extrapolate(S, 2);
    apic_cpu_enforce_solid_faces(S, fp);
    apic_cpu_blur_and_curvature(S);
    bool sub_conv = true;
    mg_sum += apic_cpu_solve_pressure_mgpcg(S, dt, last_div, sub_conv);
    if (!sub_conv) all_converged = false;
    apic_cpu_extrapolate(S, 3);
    apic_cpu_enforce_solid_faces(S, fp);
    apic_cpu_g2p_and_advect(S, dt, last_speed, last_pool_z, total_hits);

    v_est = std::max(0.25f, last_speed);
    remain -= dt;
    t_now += dt;
    ++substeps;
    ++S.step_counter;
  }

  S.last_max_speed = last_speed;
  S.last_sim_time = t_now;
  S.last_collider_hits = total_hits;

  st.backend_used = ANGELO_GPUSIM_BACKEND_CPU;
  st.particle_count = S.count;
  st.active_tiles = S.active_tiles;
  st.tiles_required = S.last_tiles_required;
  st.substeps_run = substeps;
  st.mgpcg_iters_avg = substeps > 0 ? (mg_sum / substeps) : 0;
  st.grid_dims[0] = S.nx;
  st.grid_dims[1] = S.ny;
  st.grid_dims[2] = S.nz;
  st.pool_valid = S.pool_valid ? 1 : 0;
  st.converged = all_converged ? 1 : 0;
  st.collider_hits = total_hits;
  st.pressure_solver = ANGELO_APIC_PRESSURE_MGPCG;
  st.pool_level_z = last_pool_z;
  st.max_speed_m_s = last_speed;
  st.max_div = last_div;
  return ANGELO_GPUSIM_BACKEND_CPU;
}

/* ==================== BFECC / MACCORMACK STEAM & SMOKE STATE ==================== */

static inline float sample_grid_trilinear(const float *f, int32_t nx, int32_t ny, int32_t nz,
                                          float gx, float gy, float gz)
{
  gx = clampf(gx, 0.0f, float(nx - 1) - 1e-4f);
  gy = clampf(gy, 0.0f, float(ny - 1) - 1e-4f);
  gz = clampf(gz, 0.0f, float(nz - 1) - 1e-4f);
  int32_t i0 = int32_t(gx), j0 = int32_t(gy), k0 = int32_t(gz);
  int32_t i1 = std::min(nx - 1, i0 + 1);
  int32_t j1 = std::min(ny - 1, j0 + 1);
  int32_t k1 = std::min(nz - 1, k0 + 1);
  float tx = gx - float(i0), ty = gy - float(j0), tz = gz - float(k0);
  const size_t sy = size_t(nx), sz = size_t(nx) * size_t(ny);
  auto at = [&](int32_t a, int32_t b, int32_t c) -> float {
    return f[size_t(c) * sz + size_t(b) * sy + size_t(a)];
  };
  float c00 = at(i0, j0, k0) + (at(i1, j0, k0) - at(i0, j0, k0)) * tx;
  float c10 = at(i0, j1, k0) + (at(i1, j1, k0) - at(i0, j1, k0)) * tx;
  float c01 = at(i0, j0, k1) + (at(i1, j0, k1) - at(i0, j0, k1)) * tx;
  float c11 = at(i0, j1, k1) + (at(i1, j1, k1) - at(i0, j1, k1)) * tx;
  return (c00 + (c10 - c00) * ty) + ((c01 + (c11 - c01) * ty) - (c00 + (c10 - c00) * ty)) * tz;
}

static inline void sample_grid_minmax(const float *f, int32_t nx, int32_t ny, int32_t nz,
                                      float gx, float gy, float gz, float &lo, float &hi)
{
  gx = clampf(gx, 0.0f, float(nx - 1) - 1e-4f);
  gy = clampf(gy, 0.0f, float(ny - 1) - 1e-4f);
  gz = clampf(gz, 0.0f, float(nz - 1) - 1e-4f);
  int32_t i0 = int32_t(gx), j0 = int32_t(gy), k0 = int32_t(gz);
  int32_t i1 = std::min(nx - 1, i0 + 1);
  int32_t j1 = std::min(ny - 1, j0 + 1);
  int32_t k1 = std::min(nz - 1, k0 + 1);
  const size_t sy = size_t(nx), sz = size_t(nx) * size_t(ny);
  lo = 1e30f; hi = -1e30f;
  for (int32_t ck = k0; ck <= k1; ++ck) {
    for (int32_t cj = j0; cj <= j1; ++cj) {
      for (int32_t ci = i0; ci <= i1; ++ci) {
        float v = f[size_t(ck) * sz + size_t(cj) * sy + size_t(ci)];
        if (v < lo) lo = v;
        if (v > hi) hi = v;
      }
    }
  }
}

}  // namespace

struct AngeloSteamSim {
  AngeloSteamSimDesc desc{};
  int32_t requested_backend = ANGELO_GPUSIM_BACKEND_AUTO;
  int32_t active_backend = ANGELO_GPUSIM_BACKEND_CPU;

  std::vector<float> u, v, w;
  std::vector<float> u2, v2, w2;
  std::vector<float> dens, temp, fuel;
  std::vector<float> fwd, bwd, tmp;
  std::vector<float> div, p0, p1;
  std::vector<float> wx, wy, wz, omag;
  std::vector<uint8_t> solid;

  const AngeloApicBackendVTable *gpu_vt = nullptr;
  AngeloSteamGpuContext *gpu_ctx = nullptr;
};

namespace {

static int32_t steam_cpu_step_frame(AngeloSteamSim &S, const AngeloSteamFrameParams &fp,
                                    float *out_density, float *out_temperature, float *out_max_div)
{
  const int32_t nx = S.desc.nx, ny = S.desc.ny, nz = S.desc.nz;
  const size_t n3 = size_t(nx) * size_t(ny) * size_t(nz);
  const size_t sy = size_t(nx), sz = size_t(nx) * size_t(ny);
  const int32_t subs = clampi(S.desc.substeps > 0 ? S.desc.substeps : 3, 1, 12);
  const float dt = std::max(1e-5f, fp.frame_dt) / float(subs);
  const float dx = std::max(1e-5f, S.desc.dx);
  const float inv_dx = 1.0f / dx;
  const float inv_2dx = 0.5f / dx;
  const int32_t p_iters = clampi(S.desc.pressure_iters > 0 ? S.desc.pressure_iters : 20, 4, 60);
  const float dec_d = std::exp(-std::max(0.0f, S.desc.density_decay) * dt);
  const float dec_t = std::exp(-std::max(0.0f, S.desc.cooling_rate) * dt);
  const float dec_f = std::exp(-0.15f * dt);
  const bool use_bfecc = (S.desc.advection_mode == ANGELO_STEAM_ADVECT_BFECC);
  float t_now = fp.sim_time;
  float max_div = 0.0f;

  auto is_solid = [&](int32_t i, int32_t j, int32_t k) -> bool {
    if (i <= 0 || j <= 0 || k <= 0 || i >= nx - 1 || j >= ny - 1 || k >= nz - 1) return true;
    const size_t idx = size_t(k) * sz + size_t(j) * sy + size_t(i);
    if (S.solid[idx] != 0u) return true;
    if (fp.emitter_kind == 1) {
      float pz = S.desc.domain_min[2] + (float(k) + 0.5f) * dx;
      float px = S.desc.domain_min[0] + (float(i) + 0.5f) * dx - fp.emitter_pos[0];
      float py = S.desc.domain_min[1] + (float(j) + 0.5f) * dx - fp.emitter_pos[1];
      if (pz < fp.liquid_level_z && (px * px + py * py) <= fp.emitter_radius_m * fp.emitter_radius_m) {
        return true;
      }
    }
    return false;
  };

  auto advect_scalar_bfecc = [&](std::vector<float> &field, float decay) {
    /* Forward back-trace -> fwd. */
    angelo_gpu_sim::parallel_for(nz, [&](int32_t k0, int32_t k1) {
      for (int32_t k = k0; k < k1; ++k) {
        for (int32_t j = 0; j < ny; ++j) {
          for (int32_t i = 0; i < nx; ++i) {
            size_t idx = size_t(k) * sz + size_t(j) * sy + size_t(i);
            if (is_solid(i, j, k)) {
              S.fwd[idx] = 0.0f;
              continue;
            }
            float bx = float(i) - dt * inv_dx * S.u[idx];
            float by = float(j) - dt * inv_dx * S.v[idx];
            float bz = float(k) - dt * inv_dx * S.w[idx];
            S.fwd[idx] = sample_grid_trilinear(field.data(), nx, ny, nz, bx, by, bz);
          }
        }
      }
    }, 1);
    if (!use_bfecc) {
      for (size_t idx = 0; idx < n3; ++idx) field[idx] = S.fwd[idx] * decay;
      return;
    }
    /* Reverse trace fwd -> bwd. */
    angelo_gpu_sim::parallel_for(nz, [&](int32_t k0, int32_t k1) {
      for (int32_t k = k0; k < k1; ++k) {
        for (int32_t j = 0; j < ny; ++j) {
          for (int32_t i = 0; i < nx; ++i) {
            size_t idx = size_t(k) * sz + size_t(j) * sy + size_t(i);
            float fx = float(i) + dt * inv_dx * S.u[idx];
            float fy = float(j) + dt * inv_dx * S.v[idx];
            float fz = float(k) + dt * inv_dx * S.w[idx];
            S.bwd[idx] = sample_grid_trilinear(S.fwd.data(), nx, ny, nz, fx, fy, fz);
          }
        }
      }
    }, 1);
    /* MacCormack sharpen + local min/max clamp. */
    angelo_gpu_sim::parallel_for(nz, [&](int32_t k0, int32_t k1) {
      for (int32_t k = k0; k < k1; ++k) {
        for (int32_t j = 0; j < ny; ++j) {
          for (int32_t i = 0; i < nx; ++i) {
            size_t idx = size_t(k) * sz + size_t(j) * sy + size_t(i);
            if (is_solid(i, j, k)) {
              S.tmp[idx] = 0.0f;
              continue;
            }
            float bx = float(i) - dt * inv_dx * S.u[idx];
            float by = float(j) - dt * inv_dx * S.v[idx];
            float bz = float(k) - dt * inv_dx * S.w[idx];
            float lo = 0.0f, hi = 0.0f;
            sample_grid_minmax(field.data(), nx, ny, nz, bx, by, bz, lo, hi);
            float corr = S.fwd[idx] + 0.5f * (field[idx] - S.bwd[idx]);
            S.tmp[idx] = clampf(corr, lo, hi) * decay;
          }
        }
      }
    }, 1);
    field.swap(S.tmp);
  };

  for (int32_t sub = 0; sub < subs; ++sub) {
    /* 1. Injection, buoyancy, curl noise, room drift & falling-stream downward entrainment. */
    const float er2 = fp.emitter_radius_m * fp.emitter_radius_m;
    const float sr2 = fp.stream_radius_m * fp.stream_radius_m;
    angelo_gpu_sim::parallel_for(nz, [&](int32_t k0, int32_t k1) {
      for (int32_t k = k0; k < k1; ++k) {
        float pz = S.desc.domain_min[2] + (float(k) + 0.5f) * dx;
        for (int32_t j = 0; j < ny; ++j) {
          float py = S.desc.domain_min[1] + (float(j) + 0.5f) * dx;
          for (int32_t i = 0; i < nx; ++i) {
            size_t idx = size_t(k) * sz + size_t(j) * sy + size_t(i);
            if (is_solid(i, j, k)) {
              S.u[idx] = S.v[idx] = S.w[idx] = 0.0f;
              continue;
            }
            float px = S.desc.domain_min[0] + (float(i) + 0.5f) * dx;
            float emit_w = 0.0f;
            if (fp.emitter_kind == 1) {
              /* Rising liquid surface disk emitter with 4D animated wisps. */
              float rx = px - fp.emitter_pos[0], ry = py - fp.emitter_pos[1];
              float r2 = rx * rx + ry * ry;
              float dz = pz - fp.liquid_level_z;
              if (r2 <= er2 && dz >= 0.0f && dz <= dx * 4.0f) {
                float rad_f = smoothstepf(fp.emitter_radius_m, fp.emitter_radius_m * 0.25f, std::sqrt(r2));
                float n = 0.55f + 0.45f * value_noise3(px / std::max(dx * 6.0f, 1e-4f) + t_now * 0.9f,
                                                       py / std::max(dx * 6.0f, 1e-4f) - t_now * 0.7f,
                                                       t_now * 1.3f, uint32_t(S.desc.seed));
                emit_w = rad_f * smoothstepf(dx * 4.0f, 0.0f, dz) * clampf(n, 0.15f, 1.35f);
              }
            }
            else {
              float rx = px - fp.emitter_pos[0], ry = py - fp.emitter_pos[1], rz = pz - fp.emitter_pos[2];
              if (rx * rx + ry * ry + rz * rz <= er2) {
                emit_w = 1.0f;
              }
            }
            if (emit_w > 0.0f) {
              S.dens[idx] = clampf(S.dens[idx] + fp.emit_density * emit_w * dt * 12.0f, 0.0f, 5.0f);
              S.temp[idx] = clampf(S.temp[idx] + fp.emit_temp * emit_w * dt * 12.0f, 0.0f, 4.0f);
              if (S.desc.is_fire) {
                S.fuel[idx] = clampf(S.fuel[idx] + S.desc.fuel_rate * emit_w * dt * 8.0f, 0.0f, 2.0f);
              }
            }
            if (S.desc.is_fire && S.fuel[idx] > 1e-4f && S.temp[idx] > 0.2f) {
              float burn = std::min(S.fuel[idx], 0.35f * dt * 24.0f);
              S.fuel[idx] -= burn;
              S.temp[idx] += burn * 2.2f;
              S.dens[idx] += burn * 0.35f;
            }
            /* Thermal buoyancy + ambient drift + 2-octave curl noise. */
            float th = std::min(S.temp[idx], 2.0f);
            S.w[idx] += dt * (S.desc.buoyancy * th - 0.12f * S.dens[idx]);
            S.u[idx] += dt * S.desc.ambient_drift[0];
            S.v[idx] += dt * S.desc.ambient_drift[1];
            S.w[idx] += dt * S.desc.ambient_drift[2];
            if (S.desc.curl_strength > 1e-5f && (S.dens[idx] > 0.01f || th > 0.05f)) {
              float cx, cy, cz;
              float sc = 1.0f / std::max(dx * 10.0f, 1e-4f);
              curl_noise_2oct(px * sc, py * sc, pz * sc, t_now, uint32_t(S.desc.seed), cx, cy, cz);
              S.u[idx] += dt * S.desc.curl_strength * cx;
              S.v[idx] += dt * S.desc.curl_strength * cy;
              S.w[idx] += dt * S.desc.curl_strength * cz;
            }
            /* Downward entrainment along a pouring liquid stream. */
            if (fp.stream_active && sr2 > 1e-10f && pz > fp.liquid_level_z) {
              float sx = px - fp.stream_axis_xy[0], sy_ = py - fp.stream_axis_xy[1];
              if (sx * sx + sy_ * sy_ <= sr2) {
                float drag_t = clampf(dt * 12.0f, 0.0f, 0.7f);
                S.w[idx] += drag_t * (fp.stream_drag_vel_z - S.w[idx]);
              }
            }
          }
        }
      }
    }, 1);

    /* 2. Fedkiw vorticity confinement. */
    if (S.desc.vorticity > 1e-4f) {
      angelo_gpu_sim::parallel_for(nz - 2, [&](int32_t k0, int32_t k1) {
        for (int32_t k = k0 + 1; k < k1 + 1; ++k) {
          for (int32_t j = 1; j < ny - 1; ++j) {
            for (int32_t i = 1; i < nx - 1; ++i) {
              size_t idx = size_t(k) * sz + size_t(j) * sy + size_t(i);
              float ox = inv_2dx * ((S.w[idx + sy] - S.w[idx - sy]) - (S.v[idx + sz] - S.v[idx - sz]));
              float oy = inv_2dx * ((S.u[idx + sz] - S.u[idx - sz]) - (S.w[idx + 1] - S.w[idx - 1]));
              float oz = inv_2dx * ((S.v[idx + 1] - S.v[idx - 1]) - (S.u[idx + sy] - S.u[idx - sy]));
              S.wx[idx] = ox; S.wy[idx] = oy; S.wz[idx] = oz;
              S.omag[idx] = std::sqrt(ox * ox + oy * oy + oz * oz) + 1e-6f;
            }
          }
        }
      }, 1);
      const float sv = dt * S.desc.vorticity * dx;
      angelo_gpu_sim::parallel_for(nz - 2, [&](int32_t k0, int32_t k1) {
        for (int32_t k = k0 + 1; k < k1 + 1; ++k) {
          for (int32_t j = 1; j < ny - 1; ++j) {
            for (int32_t i = 1; i < nx - 1; ++i) {
              if (is_solid(i, j, k)) continue;
              size_t idx = size_t(k) * sz + size_t(j) * sy + size_t(i);
              float gx = inv_2dx * (S.omag[idx + 1] - S.omag[idx - 1]);
              float gy = inv_2dx * (S.omag[idx + sy] - S.omag[idx - sy]);
              float gz = inv_2dx * (S.omag[idx + sz] - S.omag[idx - sz]);
              float gl = std::sqrt(gx * gx + gy * gy + gz * gz) + 1e-6f;
              gx /= gl; gy /= gl; gz /= gl;
              S.u[idx] += sv * (gy * S.wz[idx] - gz * S.wy[idx]);
              S.v[idx] += sv * (gz * S.wx[idx] - gx * S.wz[idx]);
              S.w[idx] += sv * (gx * S.wy[idx] - gy * S.wx[idx]);
            }
          }
        }
      }, 1);
    }

    /* 3. RK2 Midpoint Velocity Self-Advection (before projection so scalars advect on div-free u!). */
    angelo_gpu_sim::parallel_for(nz, [&](int32_t k0, int32_t k1) {
      for (int32_t k = k0; k < k1; ++k) {
        for (int32_t j = 0; j < ny; ++j) {
          for (int32_t i = 0; i < nx; ++i) {
            size_t idx = size_t(k) * sz + size_t(j) * sy + size_t(i);
            if (is_solid(i, j, k)) {
              S.u2[idx] = S.v2[idx] = S.w2[idx] = 0.0f;
              continue;
            }
            float mx = float(i) - 0.5f * dt * inv_dx * S.u[idx];
            float my = float(j) - 0.5f * dt * inv_dx * S.v[idx];
            float mz = float(k) - 0.5f * dt * inv_dx * S.w[idx];
            float mu = sample_grid_trilinear(S.u.data(), nx, ny, nz, mx, my, mz);
            float mv = sample_grid_trilinear(S.v.data(), nx, ny, nz, mx, my, mz);
            float mw = sample_grid_trilinear(S.w.data(), nx, ny, nz, mx, my, mz);
            float bx = float(i) - dt * inv_dx * mu;
            float by = float(j) - dt * inv_dx * mv;
            float bz = float(k) - dt * inv_dx * mw;
            S.u2[idx] = sample_grid_trilinear(S.u.data(), nx, ny, nz, bx, by, bz);
            S.v2[idx] = sample_grid_trilinear(S.v.data(), nx, ny, nz, bx, by, bz);
            S.w2[idx] = sample_grid_trilinear(S.w.data(), nx, ny, nz, bx, by, bz);
          }
        }
      }
    }, 1);
    S.u.swap(S.u2); S.v.swap(S.v2); S.w.swap(S.w2);

    /* 4. Pressure projection (div -> Jacobi with Neumann solid BCs -> grad subtract). */
    std::memset(S.p0.data(), 0, n3 * sizeof(float));
    angelo_gpu_sim::parallel_for(nz - 2, [&](int32_t k0, int32_t k1) {
      for (int32_t k = k0 + 1; k < k1 + 1; ++k) {
        for (int32_t j = 1; j < ny - 1; ++j) {
          for (int32_t i = 1; i < nx - 1; ++i) {
            size_t idx = size_t(k) * sz + size_t(j) * sy + size_t(i);
            if (is_solid(i, j, k)) {
              S.div[idx] = 0.0f;
              continue;
            }
            S.div[idx] = -0.5f * dx * ((S.u[idx + 1] - S.u[idx - 1]) +
                                       (S.v[idx + sy] - S.v[idx - sy]) +
                                       (S.w[idx + sz] - S.w[idx - sz]));
          }
        }
      }
    }, 1);

    for (int32_t it = 0; it < p_iters; ++it) {
      angelo_gpu_sim::parallel_for(nz - 2, [&](int32_t k0, int32_t k1) {
        for (int32_t k = k0 + 1; k < k1 + 1; ++k) {
          for (int32_t j = 1; j < ny - 1; ++j) {
            for (int32_t i = 1; i < nx - 1; ++i) {
              size_t idx = size_t(k) * sz + size_t(j) * sy + size_t(i);
              if (is_solid(i, j, k)) {
                S.p1[idx] = 0.0f;
                continue;
              }
              float pc = S.p0[idx];
              float sum = S.div[idx];
              sum += is_solid(i - 1, j, k) ? pc : S.p0[idx - 1];
              sum += is_solid(i + 1, j, k) ? pc : S.p0[idx + 1];
              sum += is_solid(i, j - 1, k) ? pc : S.p0[idx - sy];
              sum += is_solid(i, j + 1, k) ? pc : S.p0[idx + sy];
              sum += is_solid(i, j, k - 1) ? pc : S.p0[idx - sz];
              sum += is_solid(i, j, k + 1) ? pc : S.p0[idx + sz];
              S.p1[idx] = sum / 6.0f;
            }
          }
        }
      }, 1);
      S.p0.swap(S.p1);
    }

    angelo_gpu_sim::parallel_for(nz - 2, [&](int32_t k0, int32_t k1) {
      for (int32_t k = k0 + 1; k < k1 + 1; ++k) {
        for (int32_t j = 1; j < ny - 1; ++j) {
          for (int32_t i = 1; i < nx - 1; ++i) {
            size_t idx = size_t(k) * sz + size_t(j) * sy + size_t(i);
            if (is_solid(i, j, k)) {
              S.u[idx] = S.v[idx] = S.w[idx] = 0.0f;
              continue;
            }
            float pc = S.p0[idx];
            float pxp = is_solid(i + 1, j, k) ? pc : S.p0[idx + 1];
            float pxm = is_solid(i - 1, j, k) ? pc : S.p0[idx - 1];
            float pyp = is_solid(i, j + 1, k) ? pc : S.p0[idx + sy];
            float pym = is_solid(i, j - 1, k) ? pc : S.p0[idx - sy];
            float pzp = is_solid(i, j, k + 1) ? pc : S.p0[idx + sz];
            float pzm = is_solid(i, j, k - 1) ? pc : S.p0[idx - sz];
            S.u[idx] -= inv_2dx * (pxp - pxm);
            S.v[idx] -= inv_2dx * (pyp - pym);
            S.w[idx] -= inv_2dx * (pzp - pzm);
          }
        }
      }
    }, 1);

    /* 5. BFECC / MacCormack scalar advection on strictly projected divergence-free velocity. */
    advect_scalar_bfecc(S.dens, dec_d);
    advect_scalar_bfecc(S.temp, dec_t);
    if (S.desc.is_fire) advect_scalar_bfecc(S.fuel, dec_f);

    t_now += dt;
  }

  for (int32_t k = 1; k < nz - 1; ++k) {
    for (int32_t j = 1; j < ny - 1; ++j) {
      for (int32_t i = 1; i < nx - 1; ++i) {
        if (is_solid(i, j, k)) continue;
        size_t idx = size_t(k) * sz + size_t(j) * sy + size_t(i);
        float d = std::fabs(inv_2dx * ((S.u[idx + 1] - S.u[idx - 1]) +
                                       (S.v[idx + sy] - S.v[idx - sy]) +
                                       (S.w[idx + sz] - S.w[idx - sz])));
        if (d > max_div) max_div = d;
      }
    }
  }
  if (out_density) std::memcpy(out_density, S.dens.data(), n3 * sizeof(float));
  if (out_temperature) std::memcpy(out_temperature, S.temp.data(), n3 * sizeof(float));
  if (out_max_div) *out_max_div = max_div;
  return ANGELO_GPUSIM_BACKEND_CPU;
}

static bool apic_vtable_has_apic(const AngeloApicBackendVTable *vt)
{
  return vt && vt->apic_create && vt->apic_destroy && vt->apic_step_substeps &&
         vt->apic_read_particles && vt->apic_read_surface_grid;
}

static bool apic_vtable_has_steam(const AngeloApicBackendVTable *vt)
{
  return vt && vt->steam_create && vt->steam_destroy && vt->steam_step_frame;
}

static const AngeloApicBackendVTable *resolve_gpu_vtable(int32_t backend, bool for_steam = false)
{
  if (backend == ANGELO_GPUSIM_BACKEND_CPU) return nullptr;
  auto ok = [&](const AngeloApicBackendVTable *vt) {
    return for_steam ? apic_vtable_has_steam(vt) : apic_vtable_has_apic(vt);
  };
#ifdef __APPLE__
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_METAL) {
    if (const AngeloApicBackendVTable *vt = angelo_gpu_sim_metal_apic_vtable(); ok(vt)) return vt;
    if (backend == ANGELO_GPUSIM_BACKEND_METAL) return nullptr;
  }
#endif
#ifdef ANGELO_GPUSIM_HAS_CUDA
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_CUDA) {
    if (const AngeloApicBackendVTable *vt = angelo_gpu_sim_cuda_apic_vtable(); ok(vt)) return vt;
    if (backend == ANGELO_GPUSIM_BACKEND_CUDA) return nullptr;
  }
#endif
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_HIP) {
    if (const AngeloApicBackendVTable *vt = angelo_gpu_sim_hip_apic_vtable(); ok(vt)) return vt;
    if (backend == ANGELO_GPUSIM_BACKEND_HIP) return nullptr;
  }
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_ONEAPI) {
    if (const AngeloApicBackendVTable *vt = angelo_gpu_sim_oneapi_apic_vtable(); ok(vt)) return vt;
    if (backend == ANGELO_GPUSIM_BACKEND_ONEAPI) return nullptr;
  }
  return nullptr;
}

}  // namespace

/* ==================== EXPORTED C API ==================== */

extern "C" {

ANGELO_GPUSIM_API int32_t angelo_apic_backend_info(AngeloGpuSimBackendInfoV2 *out)
{
  if (!out) return -1;
  angelo_gpu_sim_backend_info_v2(out);
  return 0;
}

ANGELO_GPUSIM_API int32_t angelo_apic_backend_caps(AngeloApicBackendCaps *out)
{
  if (!out) return -1;
  std::memset(out, 0, sizeof(*out));
  AngeloGpuSimBackendInfoV2 base{};
  angelo_gpu_sim_backend_info_v2(&base);

#ifdef __APPLE__
  if (base.has_metal) {
    const AngeloApicBackendVTable *mvt = angelo_gpu_sim_metal_apic_vtable();
    out->has_apic_metal = apic_vtable_has_apic(mvt) ? 1 : 0;
    out->has_steam_metal = apic_vtable_has_steam(mvt) ? 1 : 0;
  }
#endif
#ifdef ANGELO_GPUSIM_HAS_CUDA
  if (base.has_cuda) {
    const AngeloApicBackendVTable *cvt = angelo_gpu_sim_cuda_apic_vtable();
    out->has_apic_cuda = apic_vtable_has_apic(cvt) ? 1 : 0;
    out->has_steam_cuda = apic_vtable_has_steam(cvt) ? 1 : 0;
  }
#endif
  if (base.has_hip) {
    const AngeloApicBackendVTable *hvt = angelo_gpu_sim_hip_apic_vtable();
    out->has_apic_hip = apic_vtable_has_apic(hvt) ? 1 : 0;
    out->has_steam_hip = apic_vtable_has_steam(hvt) ? 1 : 0;
  }
  if (base.has_oneapi) {
    const AngeloApicBackendVTable *ovt = angelo_gpu_sim_oneapi_apic_vtable();
    out->has_apic_oneapi = apic_vtable_has_apic(ovt) ? 1 : 0;
    out->has_steam_oneapi = apic_vtable_has_steam(ovt) ? 1 : 0;
  }

  out->recommended_apic_backend = ANGELO_GPUSIM_BACKEND_CPU;
  if (out->has_apic_metal) out->recommended_apic_backend = ANGELO_GPUSIM_BACKEND_METAL;
  else if (out->has_apic_cuda) out->recommended_apic_backend = ANGELO_GPUSIM_BACKEND_CUDA;
  else if (out->has_apic_hip) out->recommended_apic_backend = ANGELO_GPUSIM_BACKEND_HIP;
  else if (out->has_apic_oneapi) out->recommended_apic_backend = ANGELO_GPUSIM_BACKEND_ONEAPI;

  out->recommended_steam_backend = ANGELO_GPUSIM_BACKEND_CPU;
  if (out->has_steam_metal) out->recommended_steam_backend = ANGELO_GPUSIM_BACKEND_METAL;
  else if (out->has_steam_cuda) out->recommended_steam_backend = ANGELO_GPUSIM_BACKEND_CUDA;
  else if (out->has_steam_hip) out->recommended_steam_backend = ANGELO_GPUSIM_BACKEND_HIP;
  else if (out->has_steam_oneapi) out->recommended_steam_backend = ANGELO_GPUSIM_BACKEND_ONEAPI;

  out->max_particles = 5000000;
  out->max_tiles = 32768;
  out->max_grid_axis = 512;
  out->tile_size = kTileSide;
  if (out->recommended_apic_backend != ANGELO_GPUSIM_BACKEND_CPU) {
    std::snprintf(out->device_name, sizeof(out->device_name), "%.127s", base.device_name);
    std::snprintf(out->apic_pressure_solver, sizeof(out->apic_pressure_solver), "PCG_RBGS");
  }
  else {
    std::snprintf(out->device_name, sizeof(out->device_name), "CPU C++17 (%u threads)",
                  std::max(1u, std::thread::hardware_concurrency()));
    std::snprintf(out->apic_pressure_solver, sizeof(out->apic_pressure_solver), "MGPCG");
  }
  return 0;
}

ANGELO_GPUSIM_API AngeloApicSim *angelo_apic_create(const AngeloApicFluidDesc *desc,
                                                    int32_t backend)
{
  if (!desc || desc->max_particles < 16 || desc->max_particles > 5000000 ||
      !std::isfinite(desc->dx) || desc->dx < 1e-4f || desc->dx > 1.0f)
  {
    return nullptr;
  }
  const float sx = desc->domain_max[0] - desc->domain_min[0];
  const float sy = desc->domain_max[1] - desc->domain_min[1];
  const float sz = desc->domain_max[2] - desc->domain_min[2];
  if (!std::isfinite(sx) || !std::isfinite(sy) || !std::isfinite(sz) ||
      sx <= 0.0f || sy <= 0.0f || sz <= 0.0f)
  {
    return nullptr;
  }
  /* Reject unrepresentable domains instead of silently clamping grid < requested span! */
  const int32_t raw_nx = ((int32_t(std::ceil(sx / desc->dx)) + 7) / 8) * 8;
  const int32_t raw_ny = ((int32_t(std::ceil(sy / desc->dx)) + 7) / 8) * 8;
  const int32_t raw_nz = ((int32_t(std::ceil(sz / desc->dx)) + 7) / 8) * 8;
  if (raw_nx > 512 || raw_ny > 512 || raw_nz > 512) {
    return nullptr;
  }

  auto *S = new (std::nothrow) AngeloApicSim();
  if (!S) return nullptr;
  S->desc = *desc;
  S->desc.max_tiles = clampi(desc->max_tiles > 0 ? desc->max_tiles : 6500, 64, 32768);
  S->desc.particles_per_cell = clampi(desc->particles_per_cell > 0 ? desc->particles_per_cell : 8, 1, 16);
  S->desc.mgpcg_max_iters = clampi(desc->mgpcg_max_iters > 0 ? desc->mgpcg_max_iters : 32, 4, 100);
  S->desc.cfl = clampf(desc->cfl > 0.0f ? desc->cfl : 1.4f, 0.2f, 2.5f);
  S->desc.capillary_cfl = clampf(desc->capillary_cfl > 0.0f ? desc->capillary_cfl : 1.3f, 0.4f, 2.5f);
  S->desc.rest_density = (desc->rest_density > 1.0f) ? desc->rest_density : 1000.0f;
  S->desc.mgpcg_tol = (desc->mgpcg_tol > 0.0f) ? desc->mgpcg_tol : 1e-4f;
  S->requested_backend = backend;

  S->nx = std::max(16, raw_nx);
  S->ny = std::max(16, raw_ny);
  S->nz = std::max(16, raw_nz);
  S->bx = S->nx / kTileSide;
  S->by = S->ny / kTileSide;
  S->bz = S->nz / kTileSide;
  S->max_tiles = std::min(S->desc.max_tiles, S->bx * S->by * S->bz);
  S->desc.max_tiles = S->max_tiles;
  S->capacity = S->desc.max_particles;
  S->pool_level_z = S->desc.domain_min[2];

  /* Attach GPU backend first so we avoid allocating 1.78 GB of unused CPU tile buffers on GPU! */
  if (const AngeloApicBackendVTable *vt = resolve_gpu_vtable(backend, false)) {
    S->gpu_ctx = vt->apic_create(&S->desc, S->nx, S->ny, S->nz);
    if (S->gpu_ctx) {
      S->gpu_vt = vt;
      S->active_backend = vt->backend_id;
    }
  }
  /* Explicit GPU backend request must NOT silently fall back to CPU. */
  if (backend != ANGELO_GPUSIM_BACKEND_AUTO && backend != ANGELO_GPUSIM_BACKEND_CPU && !S->gpu_ctx) {
    delete S;
    return nullptr;
  }

  try {
    S->pos.assign(size_t(S->capacity) * 3u, 0.0f);
    S->vel.assign(size_t(S->capacity) * 3u, 0.0f);
    S->C.assign(size_t(S->capacity) * 9u, 0.0f);
    S->age.assign(size_t(S->capacity), 0.0f);
    if (!S->gpu_ctx) {
      if (!S->ensure_cpu_buffers()) {
        delete S;
        return nullptr;
      }
    }
  }
  catch (...) {
    if (S->gpu_vt && S->gpu_vt->apic_destroy && S->gpu_ctx) {
      S->gpu_vt->apic_destroy(S->gpu_ctx);
    }
    delete S;
    return nullptr;
  }
  return S;
}

ANGELO_GPUSIM_API void angelo_apic_destroy(AngeloApicSim *sim)
{
  if (!sim) return;
  if (sim->gpu_vt && sim->gpu_vt->apic_destroy && sim->gpu_ctx) {
    sim->gpu_vt->apic_destroy(sim->gpu_ctx);
  }
  delete sim;
}

ANGELO_GPUSIM_API int32_t angelo_apic_voxelize_colliders(AngeloApicSim *sim,
                                                         const float *collider_tris,
                                                         int32_t num_collider_tris,
                                                         float wall_thickness_m)
{
  if (!sim || !collider_tris || num_collider_tris <= 0) return ANGELO_APIC_ERR_INVALID_ARG;
  const float dx = sim->desc.dx;
  const float sx = std::max(1e-5f, float(sim->nx) * dx);
  const float sy = std::max(1e-5f, float(sim->ny) * dx);
  const float sz = std::max(1e-5f, float(sim->nz) * dx);
  /* Cap mesh SDF volume at <= 256^3 (64 MiB) so 512^3 domains work cleanly without rc=-2! */
  const int32_t mnx = std::min(sim->nx, 256);
  const int32_t mny = std::min(sim->ny, 256);
  const int32_t mnz = std::min(sim->nz, 256);
  const float mdx = sx / float(mnx);
  const float mdy = sy / float(mny);
  const float mdz = sz / float(mnz);
  const float max_cell = std::max({mdx, mdy, mdz});
  const float thick = std::max(max_cell * 0.75f, wall_thickness_m);
  const float band = thick + max_cell * 2.5f;

  try {
    sim->msdf_nx = mnx; sim->msdf_ny = mny; sim->msdf_nz = mnz;
    sim->msdf_dx[0] = mdx; sim->msdf_dx[1] = mdy; sim->msdf_dx[2] = mdz;
    sim->mesh_solid_phi.assign(size_t(mnx) * size_t(mny) * size_t(mnz), 1e3f);

    const int32_t gnx = std::max(4, std::min(32, mnx / 4));
    const int32_t gny = std::max(4, std::min(32, mny / 4));
    const int32_t gnz = std::max(4, std::min(32, mnz / 4));
    std::vector<std::vector<int32_t>> bins(size_t(gnx) * size_t(gny) * size_t(gnz));

    for (int32_t t = 0; t < num_collider_tris; ++t) {
      const float *tr = collider_tris + size_t(t) * 9u;
      float tmin_x = std::min({tr[0], tr[3], tr[6]}) - band;
      float tmax_x = std::max({tr[0], tr[3], tr[6]}) + band;
      float tmin_y = std::min({tr[1], tr[4], tr[7]}) - band;
      float tmax_y = std::max({tr[1], tr[4], tr[7]}) + band;
      float tmin_z = std::min({tr[2], tr[5], tr[8]}) - band;
      float tmax_z = std::max({tr[2], tr[5], tr[8]}) + band;
      int32_t bx0 = clampi(int32_t(std::floor((tmin_x - sim->desc.domain_min[0]) / sx * float(gnx))), 0, gnx - 1);
      int32_t bx1 = clampi(int32_t(std::floor((tmax_x - sim->desc.domain_min[0]) / sx * float(gnx))), 0, gnx - 1);
      int32_t by0 = clampi(int32_t(std::floor((tmin_y - sim->desc.domain_min[1]) / sy * float(gny))), 0, gny - 1);
      int32_t by1 = clampi(int32_t(std::floor((tmax_y - sim->desc.domain_min[1]) / sy * float(gny))), 0, gny - 1);
      int32_t bz0 = clampi(int32_t(std::floor((tmin_z - sim->desc.domain_min[2]) / sz * float(gnz))), 0, gnz - 1);
      int32_t bz1 = clampi(int32_t(std::floor((tmax_z - sim->desc.domain_min[2]) / sz * float(gnz))), 0, gnz - 1);
      for (int32_t cz = bz0; cz <= bz1; ++cz) {
        for (int32_t cy = by0; cy <= by1; ++cy) {
          for (int32_t cx = bx0; cx <= bx1; ++cx) {
            bins[(size_t(cz) * size_t(gny) + size_t(cy)) * size_t(gnx) + size_t(cx)].push_back(t);
          }
        }
      }
    }

    angelo_gpu_sim::parallel_for(mnz, [&](int32_t k0, int32_t k1) {
      for (int32_t k = k0; k < k1; ++k) {
        float pz = sim->desc.domain_min[2] + (float(k) + 0.5f) * mdz;
        int32_t gz = clampi(int32_t((pz - sim->desc.domain_min[2]) / sz * float(gnz)), 0, gnz - 1);
        for (int32_t j = 0; j < mny; ++j) {
          float py = sim->desc.domain_min[1] + (float(j) + 0.5f) * mdy;
          int32_t gy = clampi(int32_t((py - sim->desc.domain_min[1]) / sy * float(gny)), 0, gny - 1);
          for (int32_t i = 0; i < mnx; ++i) {
            float px = sim->desc.domain_min[0] + (float(i) + 0.5f) * mdx;
            int32_t gx = clampi(int32_t((px - sim->desc.domain_min[0]) / sx * float(gnx)), 0, gnx - 1);
            const auto &bin = bins[(size_t(gz) * size_t(gny) + size_t(gy)) * size_t(gnx) + size_t(gx)];
            if (bin.empty()) continue;
            float best_d2 = band * band;
            for (int32_t ti : bin) {
              float qx, qy, qz;
              float d2 = point_tri_dist2(px, py, pz, collider_tris + size_t(ti) * 9u, qx, qy, qz);
              if (d2 < best_d2) best_d2 = d2;
            }
            size_t idx = (size_t(k) * size_t(mny) + size_t(j)) * size_t(mnx) + size_t(i);
            sim->mesh_solid_phi[idx] = std::sqrt(best_d2) - thick;
          }
        }
      }
    }, 1);
    sim->has_mesh_sdf = true;
  }
  catch (...) {
    sim->has_mesh_sdf = false;
    sim->mesh_solid_phi.clear();
    return ANGELO_APIC_ERR_DEVICE_FAIL;
  }

  /* Compose union with any existing lathe vessel SDF! */
  if (!sim->rebuild_dense_solid_if_fits()) {
    return ANGELO_APIC_ERR_DEVICE_FAIL;
  }
  sim->gpu_solid_dirty = sim->has_dense_solid;
  if (sim->gpu_vt && sim->gpu_vt->apic_upload_solid && sim->gpu_ctx && sim->has_dense_solid) {
    int32_t rc = sim->gpu_vt->apic_upload_solid(
        sim->gpu_ctx, sim->solid_phi.data(), sim->solid_open.data(), int32_t(sim->solid_phi.size()));
    if (rc < 0) return rc;
    sim->gpu_solid_dirty = false;
  }
  return 0;
}

ANGELO_GPUSIM_API int32_t angelo_apic_set_lathe_container(AngeloApicSim *sim,
                                                          const float center_xy[2],
                                                          const AngeloApicLatheRing *rings,
                                                          int32_t num_rings,
                                                          float floor_z_m)
{
  if (!sim || !center_xy || !rings || num_rings < 2) return ANGELO_APIC_ERR_INVALID_ARG;
  try {
    sim->lathe_center_xy[0] = center_xy[0];
    sim->lathe_center_xy[1] = center_xy[1];
    sim->lathe_floor_z = floor_z_m;
    sim->lathe_rings.assign(rings, rings + num_rings);
    sim->has_lathe = true;
  }
  catch (...) {
    return ANGELO_APIC_ERR_DEVICE_FAIL;
  }

  /* Compose union with any existing mesh collider SDF (works at full 512^3!). */
  if (!sim->rebuild_dense_solid_if_fits()) {
    return ANGELO_APIC_ERR_DEVICE_FAIL;
  }
  sim->gpu_solid_dirty = sim->has_dense_solid;
  if (sim->gpu_vt && sim->gpu_vt->apic_upload_solid && sim->gpu_ctx && sim->has_dense_solid) {
    int32_t rc = sim->gpu_vt->apic_upload_solid(
        sim->gpu_ctx, sim->solid_phi.data(), sim->solid_open.data(), int32_t(sim->solid_phi.size()));
    if (rc < 0) return rc;
    sim->gpu_solid_dirty = false;
  }
  return 0;
}

ANGELO_GPUSIM_API int32_t angelo_apic_seed_particles(AngeloApicSim *sim,
                                                     const float *pos_xyz,
                                                     const float *vel_xyz,
                                                     const float *birth_time,
                                                     int32_t count)
{
  if (!sim || !pos_xyz || count < 0 || count > sim->capacity) return ANGELO_APIC_ERR_INVALID_ARG;
  sim->count = count;
  if (count > 0) {
    std::memcpy(sim->pos.data(), pos_xyz, size_t(count) * 3u * sizeof(float));
    if (vel_xyz) {
      std::memcpy(sim->vel.data(), vel_xyz, size_t(count) * 3u * sizeof(float));
    }
    else {
      std::memset(sim->vel.data(), 0, size_t(count) * 3u * sizeof(float));
    }
    std::memset(sim->C.data(), 0, size_t(count) * 9u * sizeof(float));
    if (birth_time) {
      std::memcpy(sim->age.data(), birth_time, size_t(count) * sizeof(float));
    }
    else {
      std::memset(sim->age.data(), 0, size_t(count) * sizeof(float));
    }
  }
  sim->gpu_particles_dirty = true;
  if (sim->gpu_vt && sim->gpu_vt->apic_upload_particles && sim->gpu_ctx) {
    int32_t rc = sim->gpu_vt->apic_upload_particles(
        sim->gpu_ctx, sim->pos.data(), sim->vel.data(), sim->C.data(), sim->age.data(), sim->count);
    if (rc < 0) return rc;
    sim->gpu_particles_dirty = false;
  }
  return 0;
}

ANGELO_GPUSIM_API int32_t angelo_apic_step_frame(AngeloApicSim *sim,
                                                 const AngeloApicFrameParams *params,
                                                 AngeloApicFrameStats *out_stats)
{
  if (!sim || !params || !std::isfinite(params->frame_dt) || params->frame_dt <= 0.0f) {
    return ANGELO_APIC_ERR_INVALID_ARG;
  }
  auto t0 = std::chrono::steady_clock::now();
  AngeloApicFrameStats st{};

  /* Dispatch to active GPU backend (Metal / CUDA / HIP) when attached!
   * Note: for 512^3 sparse analytic solids (>67M dense cells), CPU handles exact analytic SDF. */
  if (sim->gpu_vt && sim->gpu_vt->apic_step_substeps && sim->gpu_ctx &&
      (!sim->has_solid || sim->has_dense_solid))
  {
    if (sim->gpu_solid_dirty && sim->has_dense_solid && sim->gpu_vt->apic_upload_solid) {
      int32_t urc = sim->gpu_vt->apic_upload_solid(
          sim->gpu_ctx, sim->solid_phi.data(), sim->solid_open.data(), int32_t(sim->solid_phi.size()));
      if (urc < 0) return urc;
      sim->gpu_solid_dirty = false;
    }
    if (sim->gpu_particles_dirty && sim->gpu_vt->apic_upload_particles) {
      int32_t prc = sim->gpu_vt->apic_upload_particles(
          sim->gpu_ctx, sim->pos.data(), sim->vel.data(), sim->C.data(), sim->age.data(), sim->count);
      if (prc < 0) return prc;
      sim->gpu_particles_dirty = false;
    }
    /* Adaptive substep count using persisted last_max_speed + inflow speed (fixes BLOCK CFL!). */
    const float dx = sim->desc.dx;
    const float g_mag = std::sqrt(sim->desc.gravity[0] * sim->desc.gravity[0] +
                                  sim->desc.gravity[1] * sim->desc.gravity[1] +
                                  sim->desc.gravity[2] * sim->desc.gravity[2]);
    const float dt_cap = (sim->desc.surface_tension > 1e-7f)
                             ? sim->desc.capillary_cfl *
                                   std::sqrt((std::max(1.0f, sim->desc.rest_density) * dx * dx * dx) /
                                             (2.0f * kPi * sim->desc.surface_tension))
                             : params->frame_dt;
    const float max_nu = std::max(sim->desc.kinematic_viscosity, sim->desc.foam_viscosity);
    const float dt_visc = (max_nu > 1e-9f) ? ((dx * dx) / (7.0f * max_nu)) : params->frame_dt;
    const float inflow_spd = std::sqrt(params->inflow_vel[0] * params->inflow_vel[0] +
                                       params->inflow_vel[1] * params->inflow_vel[1] +
                                       params->inflow_vel[2] * params->inflow_vel[2]);
    const float v_est = std::max({0.5f, inflow_spd, sim->last_max_speed});
    const float dt_cfl = sim->desc.cfl * dx / (v_est + std::sqrt(std::max(1e-3f, g_mag) * dx));
    const float target_dt = std::min({params->frame_dt, dt_cfl, dt_cap, dt_visc});
    const int32_t max_sub = clampi(params->max_substeps > 0 ? params->max_substeps : 64, 1, 256);
    const int32_t n_sub = clampi(int32_t(std::ceil(params->frame_dt / std::max(1e-6f, target_dt))), 1, max_sub);
    const float sub_dt = params->frame_dt / float(n_sub);

    int32_t cnt = sim->count;
    int32_t act_tiles = 0, req_tiles = 0, mg_it = 0, pool_v = 0, hits = 0, psolver = ANGELO_APIC_PRESSURE_PCG_RBGS;
    float pool_z = sim->pool_level_z, max_spd = 0.0f, max_div = 0.0f;
    int32_t rc = sim->gpu_vt->apic_step_substeps(
        sim->gpu_ctx, params, n_sub, sub_dt, &cnt, &act_tiles, &req_tiles, &mg_it,
        &pool_v, &hits, &psolver, &pool_z, &max_spd, &max_div);
    if (rc > 0) {
      sim->count = cnt;
      sim->active_tiles = act_tiles;
      sim->last_tiles_required = req_tiles;
      sim->pool_level_z = pool_z;
      sim->pool_valid = (pool_v != 0);
      sim->last_max_speed = max_spd;
      sim->last_sim_time = params->sim_time + params->frame_dt;
      sim->last_collider_hits = hits;
      st.backend_used = rc;
      st.particle_count = cnt;
      st.active_tiles = act_tiles;
      st.tiles_required = req_tiles;
      st.substeps_run = n_sub;
      st.mgpcg_iters_avg = mg_it;
      st.grid_dims[0] = sim->nx;
      st.grid_dims[1] = sim->ny;
      st.grid_dims[2] = sim->nz;
      st.pool_valid = pool_v;
      st.converged = (max_div < 1.0f || mg_it < sim->desc.mgpcg_max_iters) ? 1 : 0;
      st.collider_hits = hits;
      st.pressure_solver = psolver;
      st.pool_level_z = pool_z;
      st.max_speed_m_s = max_spd;
      st.max_div = max_div;
      auto t1 = std::chrono::steady_clock::now();
      st.sim_ms = std::chrono::duration<float, std::milli>(t1 - t0).count();
      if (out_stats) *out_stats = st;
      return rc;
    }
    /* Never silently fall through to CPU after a GPU step failure (would lose device state)! */
    st.backend_used = sim->active_backend;
    st.particle_count = cnt;
    st.active_tiles = act_tiles;
    st.tiles_required = req_tiles;
    st.grid_dims[0] = sim->nx; st.grid_dims[1] = sim->ny; st.grid_dims[2] = sim->nz;
    if (out_stats) *out_stats = st;
    return rc;
  }

  int32_t rc = apic_cpu_step_frame(*sim, *params, st);
  auto t1 = std::chrono::steady_clock::now();
  st.sim_ms = std::chrono::duration<float, std::milli>(t1 - t0).count();
  if (out_stats) *out_stats = st;
  return rc;
}

ANGELO_GPUSIM_API int32_t angelo_apic_extract_surface_mesh(AngeloApicSim *sim,
                                                           const AngeloApicMeshParams *params,
                                                           float *out_verts_xyz,
                                                           int32_t *out_tris_i32,
                                                           float *out_vel_xyz,
                                                           float *out_age,
                                                           float *out_pool,
                                                           float *out_pour,
                                                           int32_t *out_num_verts,
                                                           int32_t *out_num_tris)
{
  if (!sim || !params || !out_verts_xyz || !out_tris_i32 || !out_num_verts || !out_num_tris) {
    return ANGELO_APIC_ERR_INVALID_ARG;
  }
  *out_num_verts = 0;
  *out_num_tris = 0;

  const bool using_gpu = (sim->gpu_vt && sim->gpu_vt->apic_read_surface_grid && sim->gpu_ctx &&
                          (!sim->has_solid || sim->has_dense_solid));
  if (using_gpu) {
    if (!sim->ensure_readback_buffers()) return ANGELO_APIC_ERR_DEVICE_FAIL;
    int32_t act = 0;
    int32_t rrc = sim->gpu_vt->apic_read_surface_grid(
        sim->gpu_ctx, sim->c1.data(), sim->u.data(), sim->v.data(), sim->w.data(),
        sim->age_grid.data(), &act, sim->tile_coords.data(), sim->tile_map.data());
    if (rrc < 0) return rrc;
    sim->active_tiles = act;
  }
  else {
    /* CPU zero-lag reconstruction from FINAL post-advection particle positions! */
    if (!sim->ensure_cpu_buffers()) return ANGELO_APIC_ERR_DEVICE_FAIL;
    if (!apic_cpu_rebuild_surface_field(*sim)) return ANGELO_APIC_ERR_TILE_OVERFLOW;
  }
  if (sim->active_tiles <= 0) {
    return 0;
  }

  /* Compute tight AABB of active tiles (padded by 1 cell of air so Marching Cubes closes cleanly). */
  int32_t tx_min = sim->bx, ty_min = sim->by, tz_min = sim->bz;
  int32_t tx_max = -1, ty_max = -1, tz_max = -1;
  for (int32_t tid = 0; tid < sim->active_tiles; ++tid) {
    int32_t tx = sim->tile_coords[size_t(tid) * 3 + 0];
    int32_t ty = sim->tile_coords[size_t(tid) * 3 + 1];
    int32_t tz = sim->tile_coords[size_t(tid) * 3 + 2];
    tx_min = std::min(tx_min, tx); tx_max = std::max(tx_max, tx);
    ty_min = std::min(ty_min, ty); ty_max = std::max(ty_max, ty);
    tz_min = std::min(tz_min, tz); tz_max = std::max(tz_max, tz);
  }
  if (tx_max < tx_min) return 0;

  const int32_t i0 = std::max(0, tx_min * kTileSide - 1);
  const int32_t j0 = std::max(0, ty_min * kTileSide - 1);
  const int32_t k0 = std::max(0, tz_min * kTileSide - 1);
  const int32_t i1 = std::min(sim->nx - 1, (tx_max + 1) * kTileSide);
  const int32_t j1 = std::min(sim->ny - 1, (ty_max + 1) * kTileSide);
  const int32_t k1 = std::min(sim->nz - 1, (tz_max + 1) * kTileSide);
  const int32_t mnx = i1 - i0 + 1;
  const int32_t mny = j1 - j0 + 1;
  const int32_t mnz = k1 - k0 + 1;
  if (mnx < 2 || mny < 2 || mnz < 2 || mnx > 512 || mny > 512 || mnz > 512) {
    return ANGELO_APIC_ERR_DOMAIN_LIMIT;
  }

  std::vector<float> field;
  try {
    field.assign(size_t(mnx) * size_t(mny) * size_t(mnz), 1.0f);
  }
  catch (...) {
    return ANGELO_APIC_ERR_DEVICE_FAIL;
  }
  for (int32_t tid = 0; tid < sim->active_tiles; ++tid) {
    int32_t bx0 = sim->tile_coords[size_t(tid) * 3 + 0] * kTileSide;
    int32_t by0 = sim->tile_coords[size_t(tid) * 3 + 1] * kTileSide;
    int32_t bz0 = sim->tile_coords[size_t(tid) * 3 + 2] * kTileSide;
    for (int32_t local = 0; local < kTileCells; ++local) {
      int32_t i = bx0 + (local & 7);
      int32_t j = by0 + ((local >> 3) & 7);
      int32_t k = bz0 + ((local >> 6) & 7);
      if (i < i0 || i > i1 || j < j0 || j > j1 || k < k0 || k > k1) continue;
      size_t dst = (size_t(k - k0) * size_t(mny) + size_t(j - j0)) * size_t(mnx) + size_t(i - i0);
      field[dst] = 1.0f - sim->c1[size_t(tid * kTileCells + local)];
    }
  }
  /* Guarantee zero-boundary air shell so Marching Cubes closes cleanly at domain limits. */
  for (int32_t k = 0; k < mnz; ++k) {
    for (int32_t j = 0; j < mny; ++j) {
      for (int32_t i = 0; i < mnx; ++i) {
        if (i == 0 || j == 0 || k == 0 || i == mnx - 1 || j == mny - 1 || k == mnz - 1) {
          field[(size_t(k) * size_t(mny) + size_t(j)) * size_t(mnx) + size_t(i)] = 1.0f;
        }
      }
    }
  }

  const float dx = sim->desc.dx;
  const float bmin[3] = {
      sim->desc.domain_min[0] + (float(i0) + 0.5f) * dx,
      sim->desc.domain_min[1] + (float(j0) + 0.5f) * dx,
      sim->desc.domain_min[2] + (float(k0) + 0.5f) * dx,
  };
  const float bmax[3] = {
      sim->desc.domain_min[0] + (float(i1) + 0.5f) * dx,
      sim->desc.domain_min[1] + (float(j1) + 0.5f) * dx,
      sim->desc.domain_min[2] + (float(k1) + 0.5f) * dx,
  };
  const float iso_sdf = 1.0f - clampf(params->iso_level > 0.0f ? params->iso_level : 0.5f, 0.1f, 0.9f);

  int32_t n_verts = 0, n_tris = 0;
  int32_t rc = angelo_mars_marching_cubes(
      field.data(), bmin, bmax, mnx, mny, mnz, iso_sdf, 0,
      params->max_verts, params->max_tris,
      out_verts_xyz, out_tris_i32, nullptr, &n_verts, &n_tris);
  if (rc < 0) {
    /* Propagate required vertex/tri counts on -2 so callers can resize and retry cleanly! */
    *out_num_verts = n_verts;
    *out_num_tris = n_tris;
    return rc;
  }

  /* Sample per-vertex cell-centered vel, elapsed age, pool & pour weights + guarded slimming. */
  const float inv_dx = 1.0f / dx;
  const bool have_pool = sim->pool_valid || (params->pool_level_z > sim->desc.domain_min[2] + dx);
  const float pool_z = (params->pool_level_z > sim->desc.domain_min[2]) ? params->pool_level_z : sim->pool_level_z;
  const float band = std::max(dx * 3.0f, 0.004f);

  for (int32_t vi = 0; vi < n_verts; ++vi) {
    float vx_w = out_verts_xyz[size_t(vi) * 3 + 0];
    float vy_w = out_verts_xyz[size_t(vi) * 3 + 1];
    float vz_w = out_verts_xyz[size_t(vi) * 3 + 2];

    float pool_w = have_pool ? smoothstepf(pool_z + band, pool_z - band * 0.5f, vz_w) : 0.0f;
    float pour_w = 1.0f - pool_w;

    /* Only slim falling stream once a valid resting pool exists (never crush a rising pool!). */
    if (have_pool && params->stream_slim_radius_m > 1e-5f && pour_w > 0.05f) {
      float rx = vx_w - params->stream_axis_xy[0];
      float ry = vy_w - params->stream_axis_xy[1];
      float r = std::hypot(rx, ry);
      if (r > 1e-6f) {
        float r_slim = params->stream_slim_radius_m * std::tanh(r / params->stream_slim_radius_m);
        float scale = 1.0f + pour_w * (r_slim / r - 1.0f);
        vx_w = params->stream_axis_xy[0] + rx * scale;
        vy_w = params->stream_axis_xy[1] + ry * scale;
        out_verts_xyz[size_t(vi) * 3 + 0] = vx_w;
        out_verts_xyz[size_t(vi) * 3 + 1] = vy_w;
      }
    }

    int32_t ci = clampi(int32_t(std::floor((vx_w - sim->desc.domain_min[0]) * inv_dx)), 0, sim->nx - 1);
    int32_t cj = clampi(int32_t(std::floor((vy_w - sim->desc.domain_min[1]) * inv_dx)), 0, sim->ny - 1);
    int32_t ck = clampi(int32_t(std::floor((vz_w - sim->desc.domain_min[2]) * inv_dx)), 0, sim->nz - 1);
    int32_t slot = sim->cell_slot(ci, cj, ck);
    if (out_vel_xyz) {
      if (using_gpu) {
        /* GPU readback holds staggered MAC faces -> average to cell center. */
        int32_t sxp = sim->cell_slot(ci + 1, cj, ck);
        int32_t syp = sim->cell_slot(ci, cj + 1, ck);
        int32_t szp = sim->cell_slot(ci, cj, ck + 1);
        float u0 = (slot >= 0) ? sim->u[size_t(slot)] : 0.0f;
        float u1 = (sxp >= 0) ? sim->u[size_t(sxp)] : u0;
        float v0 = (slot >= 0) ? sim->v[size_t(slot)] : 0.0f;
        float v1 = (syp >= 0) ? sim->v[size_t(syp)] : v0;
        float w0 = (slot >= 0) ? sim->w[size_t(slot)] : 0.0f;
        float w1 = (szp >= 0) ? sim->w[size_t(szp)] : w0;
        out_vel_xyz[size_t(vi) * 3 + 0] = 0.5f * (u0 + u1);
        out_vel_xyz[size_t(vi) * 3 + 1] = 0.5f * (v0 + v1);
        out_vel_xyz[size_t(vi) * 3 + 2] = 0.5f * (w0 + w1);
      }
      else {
        /* CPU post-advection rebuild already stores cell-centered particle velocity! */
        out_vel_xyz[size_t(vi) * 3 + 0] = (slot >= 0) ? sim->u[size_t(slot)] : 0.0f;
        out_vel_xyz[size_t(vi) * 3 + 1] = (slot >= 0) ? sim->v[size_t(slot)] : 0.0f;
        out_vel_xyz[size_t(vi) * 3 + 2] = (slot >= 0) ? sim->w[size_t(slot)] : 0.0f;
      }
    }
    if (out_age) {
      /* True elapsed particle age in seconds (sim_time - birth_time), never raw birth timestamp! */
      float birth = (slot >= 0) ? sim->age_grid[size_t(slot)] : sim->last_sim_time;
      out_age[size_t(vi)] = std::max(0.0f, sim->last_sim_time - birth);
    }
    if (out_pool) out_pool[size_t(vi)] = pool_w;
    if (out_pour) out_pour[size_t(vi)] = pour_w;
  }

  /* Optional weighted Laplacian smoothing on pool vertices. */
  const int32_t sm_iters = clampi(params->smooth_pool_iters, 0, 4);
  if (sm_iters > 0 && n_verts > 0 && n_tris > 0 && have_pool) {
    try {
      std::vector<float> acc(static_cast<size_t>(n_verts) * 3u, 0.0f);
      std::vector<int32_t> deg(static_cast<size_t>(n_verts), 0);
      for (int32_t it = 0; it < sm_iters; ++it) {
        std::fill(acc.begin(), acc.end(), 0.0f);
        std::fill(deg.begin(), deg.end(), 0);
        for (int32_t t = 0; t < n_tris; ++t) {
          int32_t a = out_tris_i32[size_t(t) * 3 + 0];
          int32_t b = out_tris_i32[size_t(t) * 3 + 1];
          int32_t c = out_tris_i32[size_t(t) * 3 + 2];
          if (a < 0 || b < 0 || c < 0 || a >= n_verts || b >= n_verts || c >= n_verts) continue;
          auto add_e = [&](int32_t u, int32_t v) {
            acc[size_t(u) * 3 + 0] += out_verts_xyz[size_t(v) * 3 + 0];
            acc[size_t(u) * 3 + 1] += out_verts_xyz[size_t(v) * 3 + 1];
            acc[size_t(u) * 3 + 2] += out_verts_xyz[size_t(v) * 3 + 2];
            deg[size_t(u)] += 1;
          };
          add_e(a, b); add_e(b, a);
          add_e(b, c); add_e(c, b);
          add_e(c, a); add_e(a, c);
        }
        for (int32_t vi = 0; vi < n_verts; ++vi) {
          if (deg[size_t(vi)] <= 0) continue;
          float w_s = 0.35f * (out_pool ? out_pool[size_t(vi)] : 1.0f);
          if (w_s < 1e-4f) continue;
          float inv_d = 1.0f / float(deg[size_t(vi)]);
          for (int32_t c = 0; c < 3; ++c) {
            float cur = out_verts_xyz[size_t(vi) * 3 + c];
            float avg = acc[size_t(vi) * 3 + c] * inv_d;
            out_verts_xyz[size_t(vi) * 3 + c] = cur + w_s * (avg - cur);
          }
        }
      }
    }
    catch (...) {
      return ANGELO_APIC_ERR_DEVICE_FAIL;
    }
  }

  *out_num_verts = n_verts;
  *out_num_tris = n_tris;
  return 0;
}

ANGELO_GPUSIM_API int32_t angelo_apic_read_particles(AngeloApicSim *sim,
                                                     int32_t max_out,
                                                     float *out_pos_xyz,
                                                     float *out_vel_xyz,
                                                     float *out_age,
                                                     int32_t *out_count)
{
  if (!sim || !out_count || max_out < 0) return ANGELO_APIC_ERR_INVALID_ARG;
  if (sim->gpu_vt && sim->gpu_vt->apic_read_particles && sim->gpu_ctx && sim->count > 0) {
    int32_t rrc = sim->gpu_vt->apic_read_particles(sim->gpu_ctx, sim->count, sim->pos.data(),
                                                   sim->vel.data(), sim->C.data(), sim->age.data());
    if (rrc < 0) return rrc;
  }
  const int32_t n = std::min(sim->count, max_out);
  if (n > 0) {
    if (out_pos_xyz) std::memcpy(out_pos_xyz, sim->pos.data(), size_t(n) * 3u * sizeof(float));
    if (out_vel_xyz) std::memcpy(out_vel_xyz, sim->vel.data(), size_t(n) * 3u * sizeof(float));
    if (out_age) {
      for (int32_t i = 0; i < n; ++i) {
        out_age[i] = std::max(0.0f, sim->last_sim_time - sim->age[size_t(i)]);
      }
    }
  }
  *out_count = n;
  return 0;
}

/* ==================== BFECC STEAM & SMOKE C API ==================== */

ANGELO_GPUSIM_API AngeloSteamSim *angelo_steam_create(const AngeloSteamSimDesc *desc,
                                                      int32_t backend)
{
  if (!desc || desc->nx < 8 || desc->ny < 8 || desc->nz < 8 ||
      desc->nx > 192 || desc->ny > 192 || desc->nz > 224 ||
      !std::isfinite(desc->dx) || desc->dx <= 1e-6f)
  {
    return nullptr;
  }
  auto *S = new (std::nothrow) AngeloSteamSim();
  if (!S) return nullptr;
  S->desc = *desc;
  S->requested_backend = backend;

  if (const AngeloApicBackendVTable *vt = resolve_gpu_vtable(backend, true)) {
    S->gpu_ctx = vt->steam_create(&S->desc);
    if (S->gpu_ctx) {
      S->gpu_vt = vt;
      S->active_backend = vt->backend_id;
    }
  }
  /* Explicit GPU backend request must NOT silently fall back to CPU. */
  if (backend != ANGELO_GPUSIM_BACKEND_AUTO && backend != ANGELO_GPUSIM_BACKEND_CPU && !S->gpu_ctx) {
    delete S;
    return nullptr;
  }

  const size_t n3 = size_t(desc->nx) * size_t(desc->ny) * size_t(desc->nz);
  try {
    S->solid.assign(n3, 0u);
    if (!S->gpu_ctx) {
      S->u.assign(n3, 0.0f); S->v.assign(n3, 0.0f); S->w.assign(n3, 0.0f);
      S->u2.assign(n3, 0.0f); S->v2.assign(n3, 0.0f); S->w2.assign(n3, 0.0f);
      S->dens.assign(n3, 0.0f); S->temp.assign(n3, 0.0f); S->fuel.assign(n3, 0.0f);
      S->fwd.assign(n3, 0.0f); S->bwd.assign(n3, 0.0f); S->tmp.assign(n3, 0.0f);
      S->div.assign(n3, 0.0f); S->p0.assign(n3, 0.0f); S->p1.assign(n3, 0.0f);
      S->wx.assign(n3, 0.0f); S->wy.assign(n3, 0.0f); S->wz.assign(n3, 0.0f);
      S->omag.assign(n3, 0.0f);
    }
  }
  catch (...) {
    if (S->gpu_vt && S->gpu_vt->steam_destroy && S->gpu_ctx) {
      S->gpu_vt->steam_destroy(S->gpu_ctx);
    }
    delete S;
    return nullptr;
  }
  return S;
}

ANGELO_GPUSIM_API void angelo_steam_destroy(AngeloSteamSim *sim)
{
  if (!sim) return;
  if (sim->gpu_vt && sim->gpu_vt->steam_destroy && sim->gpu_ctx) {
    sim->gpu_vt->steam_destroy(sim->gpu_ctx);
  }
  delete sim;
}

ANGELO_GPUSIM_API int32_t angelo_steam_set_solid_mask(AngeloSteamSim *sim,
                                                      const uint8_t *solid_mask,
                                                      int32_t num_cells)
{
  if (!sim || !solid_mask) return ANGELO_APIC_ERR_INVALID_ARG;
  const size_t n3 = size_t(sim->desc.nx) * size_t(sim->desc.ny) * size_t(sim->desc.nz);
  if (size_t(num_cells) != n3) return ANGELO_APIC_ERR_BUFFER_TOO_SMALL;
  std::memcpy(sim->solid.data(), solid_mask, n3);
  if (sim->gpu_vt && sim->gpu_vt->steam_upload_solid && sim->gpu_ctx) {
    int32_t rc = sim->gpu_vt->steam_upload_solid(sim->gpu_ctx, solid_mask, num_cells);
    if (rc < 0) return rc;
  }
  return 0;
}

ANGELO_GPUSIM_API int32_t angelo_steam_step_frame(AngeloSteamSim *sim,
                                                  const AngeloSteamFrameParams *params,
                                                  float *out_density,
                                                  float *out_temperature,
                                                  float *out_max_div,
                                                  int32_t *out_backend_used)
{
  if (!sim || !params || !std::isfinite(params->frame_dt) || params->frame_dt <= 0.0f) {
    return ANGELO_APIC_ERR_INVALID_ARG;
  }
  if (sim->gpu_vt && sim->gpu_vt->steam_step_frame && sim->gpu_ctx) {
    int32_t rc = sim->gpu_vt->steam_step_frame(
        sim->gpu_ctx, params, out_density, out_temperature, out_max_div);
    if (rc > 0) {
      if (out_backend_used) *out_backend_used = rc;
      return rc;
    }
    /* Never silently fall through to uninitialized CPU steam buffers on GPU failure! */
    return rc;
  }
  int32_t rc = steam_cpu_step_frame(*sim, *params, out_density, out_temperature, out_max_div);
  if (out_backend_used) *out_backend_used = rc;
  return rc;
}

}  // extern "C"
