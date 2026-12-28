/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * Angelo v4.0.0 Native C++17 Multi-Core SIMD + Metal/CUDA Dispatchers for:
 *  - MARS-08: Smooth-SDF CSG Evaluator + Watertight Parallel Marching Cubes
 *  - MARS-07: Sandboxed RPN Parametric Surface / Math JIT + Watertight Gear & Lathe Mesh Kernels
 *  - MARS-05: Cross-Platform Persistent GPU / UMA Zero-Copy Buffer Heap
 */

#define ANGELO_MARS_FORGE_INTERNAL
#include "angelo_mars_forge_api.h"
#include "gpu_sim_parallel.hh"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <mutex>
#include <unordered_map>
#include <vector>

#if defined(_WIN32)
#  include <malloc.h>
#endif

namespace {

static_assert(sizeof(AngeloMarsSdfOp) == 44, "AngeloMarsSdfOp ABI layout mismatch");
static_assert(sizeof(AngeloMarsRpnInstr) == 8, "AngeloMarsRpnInstr ABI layout mismatch");

constexpr float kPi = 3.14159265358979323846f;
constexpr int32_t kMaxSdfOps = 64;
constexpr int32_t kMaxRpnInstrs = 256;
constexpr int64_t kMaxRpnVerts = 4000000LL;
constexpr int64_t kMaxHeapAllocBytes = 4LL * 1024LL * 1024LL * 1024LL;

static inline float clampf(float v, float lo, float hi)
{
  return v < lo ? lo : (v > hi ? hi : v);
}

static inline float clamp01(float v)
{
  return v < 0.0f ? 0.0f : (v > 1.0f ? 1.0f : v);
}

static void *aligned_alloc_64(size_t bytes)
{
  const size_t sz = std::max<size_t>((bytes + 63u) & ~size_t(63u), 64u);
#if defined(_WIN32)
  return _aligned_malloc(sz, 64u);
#else
  void *ptr = nullptr;
  if (posix_memalign(&ptr, 64u, sz) != 0) {
    return nullptr;
  }
  return ptr;
#endif
}

static void aligned_free_64(void *ptr)
{
  if (!ptr) {
    return;
  }
#if defined(_WIN32)
  _aligned_free(ptr);
#else
  std::free(ptr);
#endif
}

/* ==================== PERSISTENT GPU / UMA ZERO-COPY HEAP ==================== */

struct MarsHeapEntry {
  int64_t size_bytes = 0;
  int32_t backend = ANGELO_GPUSIM_BACKEND_CPU;
  int32_t unified_memory = 0;
  void *host_ptr = nullptr;
  void *native_obj = nullptr;
};

struct MarsHeapRegistry {
  std::mutex mtx;
  int64_t next_handle = 1;
  int64_t live_bytes = 0;
  std::unordered_map<int64_t, MarsHeapEntry> entries;

  ~MarsHeapRegistry()
  {
    for (auto &kv : entries) {
      free_entry_resources(kv.second);
    }
    entries.clear();
  }

  static void free_entry_resources(MarsHeapEntry &e)
  {
#ifdef __APPLE__
    if (e.backend == ANGELO_GPUSIM_BACKEND_METAL && e.native_obj) {
      angelo_mars_metal_heap_free(e.native_obj);
      e.native_obj = nullptr;
      e.host_ptr = nullptr;
      return;
    }
#endif
#ifdef ANGELO_GPUSIM_HAS_CUDA
    if (e.backend == ANGELO_GPUSIM_BACKEND_CUDA && e.native_obj) {
      angelo_mars_cuda_heap_free(e.native_obj);
      e.native_obj = nullptr;
      e.host_ptr = nullptr;
      return;
    }
#endif
    if (e.host_ptr) {
      aligned_free_64(e.host_ptr);
      e.host_ptr = nullptr;
    }
  }
};

static MarsHeapRegistry &heap_registry()
{
  static MarsHeapRegistry reg;
  return reg;
}

#ifdef __APPLE__
static bool lookup_metal_heap_buffer(const void *ptr,
                                     size_t bytes,
                                     void **out_mtl_opaque,
                                     int64_t *out_offset)
{
  if (!ptr || bytes == 0) {
    return false;
  }
  auto &reg = heap_registry();
  std::lock_guard<std::mutex> lk(reg.mtx);
  const uintptr_t addr = reinterpret_cast<uintptr_t>(ptr);
  for (const auto &kv : reg.entries) {
    const MarsHeapEntry &e = kv.second;
    if (e.backend != ANGELO_GPUSIM_BACKEND_METAL || !e.host_ptr || !e.native_obj) {
      continue;
    }
    const uintptr_t base = reinterpret_cast<uintptr_t>(e.host_ptr);
    if (addr >= base) {
      const uintptr_t off = addr - base;
      if (off <= size_t(e.size_bytes) && bytes <= size_t(e.size_bytes) - off) {
        *out_mtl_opaque = angelo_mars_metal_heap_retain(e.native_obj);
        *out_offset = int64_t(off);
        return true;
      }
    }
  }
  return false;
}
#endif

/* ==================== MARS-08: SMOOTH-SDF CSG EVALUATOR ==================== */

static inline float sdf_eval_prim(const AngeloMarsSdfOp &op, float px, float py, float pz)
{
  const float s = (op.p[7] > 1e-7f) ? op.p[7] : 1.0f;
  const float inv_s = 1.0f / s;
  const float qx = (px - op.p[4]) * inv_s;
  const float qy = (py - op.p[5]) * inv_s;
  const float qz = (pz - op.p[6]) * inv_s;
  float d = 1e6f;

  switch (op.opcode) {
    case ANGELO_MARS_SDF_SPHERE: {
      const float r = std::max(op.p[0], 0.0f);
      d = std::sqrt(qx * qx + qy * qy + qz * qz) - r;
      break;
    }
    case ANGELO_MARS_SDF_BOX: {
      const float dx = std::fabs(qx) - std::max(op.p[0], 0.0f);
      const float dy = std::fabs(qy) - std::max(op.p[1], 0.0f);
      const float dz = std::fabs(qz) - std::max(op.p[2], 0.0f);
      const float mx = std::max(dx, 0.0f);
      const float my = std::max(dy, 0.0f);
      const float mz = std::max(dz, 0.0f);
      d = std::sqrt(mx * mx + my * my + mz * mz) + std::min(std::max(dx, std::max(dy, dz)), 0.0f);
      break;
    }
    case ANGELO_MARS_SDF_CYL: {
      const float dr = std::sqrt(qx * qx + qy * qy) - std::max(op.p[0], 0.0f);
      const float dz = std::fabs(qz) - std::max(op.p[1], 0.0f);
      const float mr = std::max(dr, 0.0f);
      const float mz = std::max(dz, 0.0f);
      d = std::sqrt(mr * mr + mz * mz) + std::min(std::max(dr, dz), 0.0f);
      break;
    }
    case ANGELO_MARS_SDF_TORUS: {
      const float R = std::max(op.p[0], 0.0f);
      const float r = std::max(op.p[1], 0.0f);
      const float qr = std::sqrt(qx * qx + qy * qy) - R;
      d = std::sqrt(qr * qr + qz * qz) - r;
      break;
    }
    case ANGELO_MARS_SDF_CONE: {
      const float r1 = std::max(op.p[0], 0.0f);
      const float r2 = std::max(op.p[1], 0.0f);
      const float hh = std::max(op.p[2] * 0.5f, 1e-6f);
      const float qx_c = std::sqrt(qx * qx + qy * qy);
      const float qy_c = qz;
      const float k1x = r2;
      const float k1y = hh;
      const float k2x = r2 - r1;
      const float k2y = 2.0f * hh;
      const float ca_x = qx_c - std::min(qx_c, (qy_c < 0.0f) ? r1 : r2);
      const float ca_y = std::fabs(qy_c) - hh;
      const float k2_dot = std::max(k2x * k2x + k2y * k2y, 1e-12f);
      const float t = clamp01(((k1x - qx_c) * k2x + (k1y - qy_c) * k2y) / k2_dot);
      const float cb_x = qx_c - k1x + k2x * t;
      const float cb_y = qy_c - k1y + k2y * t;
      const float sgn = (cb_x < 0.0f && ca_y < 0.0f) ? -1.0f : 1.0f;
      d = sgn * std::sqrt(std::min(ca_x * ca_x + ca_y * ca_y, cb_x * cb_x + cb_y * cb_y));
      break;
    }
    case ANGELO_MARS_SDF_CAPSULE: {
      const float r = std::max(op.p[0], 0.0f);
      const float hh = std::max(op.p[1], 0.0f);
      const float cz = qz - clampf(qz, -hh, hh);
      d = std::sqrt(qx * qx + qy * qy + cz * cz) - r;
      break;
    }
    default:
      d = 1e6f;
      break;
  }
  return d * s;
}

static inline float sdf_eval_bool(int32_t opc, float a, float b, float k)
{
  switch (opc) {
    case ANGELO_MARS_SDF_UNION: return std::min(a, b);
    case ANGELO_MARS_SDF_DIFF: return std::max(a, -b);
    case ANGELO_MARS_SDF_INTERSECT: return std::max(a, b);
    case ANGELO_MARS_SDF_SMOOTH_UNION: {
      if (k <= 1e-6f) return std::min(a, b);
      const float h = std::max(k - std::fabs(a - b), 0.0f) / k;
      return std::min(a, b) - h * h * k * 0.25f;
    }
    case ANGELO_MARS_SDF_SMOOTH_DIFF: {
      if (k <= 1e-6f) return std::max(a, -b);
      const float h = std::max(k - std::fabs(a + b), 0.0f) / k;
      return std::max(a, -b) + h * h * k * 0.25f;
    }
    case ANGELO_MARS_SDF_SMOOTH_INTERSECT: {
      if (k <= 1e-6f) return std::max(a, b);
      const float h = std::max(k - std::fabs(a - b), 0.0f) / k;
      return std::max(a, b) + h * h * k * 0.25f;
    }
    default:
      return a;
  }
}

static inline float sdf_eval_point(const AngeloMarsSdfOp *ops,
                                   int32_t num_ops,
                                   bool has_xform,
                                   float px,
                                   float py,
                                   float pz)
{
  if (!has_xform) {
    float vals[kMaxSdfOps];
    for (int32_t i = 0; i < num_ops; ++i) {
      const AngeloMarsSdfOp &op = ops[i];
      if (op.opcode <= 5) {
        vals[i] = sdf_eval_prim(op, px, py, pz);
      }
      else if (op.opcode >= 10 && op.opcode <= 15) {
        const float a = (op.arg0 >= 0 && op.arg0 < i) ? vals[op.arg0] : 1e6f;
        const float b = (op.arg1 >= 0 && op.arg1 < i) ? vals[op.arg1] : 1e6f;
        vals[i] = sdf_eval_bool(op.opcode, a, b, op.p[0]);
      }
      else {
        vals[i] = 1e6f;
      }
    }
    const float r = vals[num_ops - 1];
    return std::isfinite(r) ? r : 1e6f;
  }

  int8_t st_node[kMaxSdfOps];
  uint8_t st_stage[kMaxSdfOps];
  float st_left[kMaxSdfOps];
  float tx_px[32];
  float tx_py[32];
  float tx_pz[32];
  float cur_x = px;
  float cur_y = py;
  float cur_z = pz;
  int32_t sp = 1;
  st_node[0] = int8_t(num_ops - 1);
  st_stage[0] = 0;
  st_left[0] = 1.0f;
  int32_t tx_sp = 0;
  float ret_val = 1e6f;
  int32_t steps = 0;

  while (sp > 0 && steps < 512) {
    ++steps;
    const int32_t top = sp - 1;
    const int32_t ni = int32_t(st_node[top]);
    if (ni < 0 || ni >= num_ops) {
      ret_val = 1e6f;
      --sp;
      continue;
    }
    const AngeloMarsSdfOp &op = ops[ni];
    const int32_t opc = op.opcode;
    const uint8_t stage = st_stage[top];

    if (opc <= 5) {
      ret_val = sdf_eval_prim(op, cur_x, cur_y, cur_z);
      --sp;
    }
    else if (opc >= 10 && opc <= 15) {
      if (stage == 0) {
        st_stage[top] = 1;
        if (sp < kMaxSdfOps) {
          st_node[sp] = int8_t(op.arg0);
          st_stage[sp] = 0;
          st_left[sp] = 0.0f;
          ++sp;
        }
        else {
          ret_val = 1e6f;
          --sp;
        }
      }
      else if (stage == 1) {
        st_left[top] = ret_val;
        st_stage[top] = 2;
        if (sp < kMaxSdfOps) {
          st_node[sp] = int8_t(op.arg1);
          st_stage[sp] = 0;
          st_left[sp] = 0.0f;
          ++sp;
        }
        else {
          ret_val = 1e6f;
          --sp;
        }
      }
      else {
        ret_val = sdf_eval_bool(opc, st_left[top], ret_val, op.p[0]);
        --sp;
      }
    }
    else if (opc == ANGELO_MARS_SDF_TRANSLATE || opc == ANGELO_MARS_SDF_SCALE) {
      if (stage == 0) {
        if (tx_sp < 32 && sp < kMaxSdfOps) {
          tx_px[tx_sp] = cur_x;
          tx_py[tx_sp] = cur_y;
          tx_pz[tx_sp] = cur_z;
          ++tx_sp;
          if (opc == ANGELO_MARS_SDF_TRANSLATE) {
            cur_x -= op.p[0];
            cur_y -= op.p[1];
            cur_z -= op.p[2];
            st_left[top] = 1.0f;
          }
          else {
            const float sx = (std::fabs(op.p[0]) > 1e-6f) ? op.p[0] : 1.0f;
            const float sy = (std::fabs(op.p[1]) > 1e-6f) ? op.p[1] : ((std::fabs(op.p[2]) <= 1e-6f) ? sx : 1.0f);
            const float sz = (std::fabs(op.p[2]) > 1e-6f) ? op.p[2] : ((std::fabs(op.p[1]) <= 1e-6f) ? sx : 1.0f);
            cur_x /= sx;
            cur_y /= sy;
            cur_z /= sz;
            st_left[top] = std::min(std::fabs(sx), std::min(std::fabs(sy), std::fabs(sz)));
          }
          st_stage[top] = 1;
          st_node[sp] = int8_t(op.arg0);
          st_stage[sp] = 0;
          st_left[sp] = 0.0f;
          ++sp;
        }
        else {
          ret_val = 1e6f;
          --sp;
        }
      }
      else {
        if (tx_sp > 0) {
          --tx_sp;
          cur_x = tx_px[tx_sp];
          cur_y = tx_py[tx_sp];
          cur_z = tx_pz[tx_sp];
        }
        ret_val *= st_left[top];
        --sp;
      }
    }
    else {
      ret_val = 1e6f;
      --sp;
    }
  }
  return std::isfinite(ret_val) ? ret_val : 1e6f;
}

static int32_t sdf_eval_grid_cpu(const AngeloMarsSdfOp *ops,
                                 int32_t num_ops,
                                 const float bmin[3],
                                 const float bmax[3],
                                 int32_t nx,
                                 int32_t ny,
                                 int32_t nz,
                                 float *out_field)
{
  bool has_xform = false;
  for (int32_t i = 0; i < num_ops; ++i) {
    if (ops[i].opcode == ANGELO_MARS_SDF_TRANSLATE || ops[i].opcode == ANGELO_MARS_SDF_SCALE) {
      has_xform = true;
      break;
    }
  }
  const float dx = (nx > 1) ? ((bmax[0] - bmin[0]) / float(nx - 1)) : 0.0f;
  const float dy = (ny > 1) ? ((bmax[1] - bmin[1]) / float(ny - 1)) : 0.0f;
  const float dz = (nz > 1) ? ((bmax[2] - bmin[2]) / float(nz - 1)) : 0.0f;
  const float bx0 = bmin[0];
  const float by0 = bmin[1];
  const float bz0 = bmin[2];

  angelo_gpu_sim::parallel_for(
      nz,
      [&](int32_t z0, int32_t z1) {
        for (int32_t iz = z0; iz < z1; ++iz) {
          const float pz = bz0 + float(iz) * dz;
          for (int32_t iy = 0; iy < ny; ++iy) {
            const float py = by0 + float(iy) * dy;
            float *row = out_field + (size_t(iz) * size_t(ny) + size_t(iy)) * size_t(nx);
            for (int32_t ix = 0; ix < nx; ++ix) {
              const float px = bx0 + float(ix) * dx;
              row[ix] = sdf_eval_point(ops, num_ops, has_xform, px, py, pz);
            }
          }
        }
      },
      1);

  return ANGELO_GPUSIM_BACKEND_CPU;
}

/* ==================== WATERTIGHT PARALLEL MARCHING CUBES TABLE ====================
 * Formally verified Montani-Scateni-Scopigno (1994) face-consistent 256-case table:
 * guarantees 0 boundary edges, 0 non-manifold edges, strictly interior diagonals,
 * and consistent outward CCW winding for ALL scalar fields (including checkerboards).
 * Corners: 0:(0,0,0), 1:(1,0,0), 2:(1,1,0), 3:(0,1,0),
 *          4:(0,0,1), 5:(1,0,1), 6:(1,1,1), 7:(0,1,1).
 */

static constexpr uint8_t kMcTriCount[256] = {
  0, 1, 1, 2, 1, 2, 2, 3, 1, 2, 2, 3, 2, 3, 3, 2,
  1, 2, 2, 3, 2, 3, 3, 4, 2, 3, 3, 4, 3, 4, 4, 3,
  1, 2, 2, 3, 2, 3, 3, 4, 2, 3, 3, 4, 3, 4, 4, 3,
  2, 3, 3, 2, 3, 4, 4, 3, 3, 4, 4, 3, 4, 5, 5, 2,
  1, 2, 2, 3, 2, 3, 3, 4, 2, 3, 3, 4, 3, 4, 4, 3,
  2, 3, 3, 4, 3, 4, 4, 5, 3, 4, 4, 5, 4, 5, 5, 4,
  2, 3, 3, 4, 3, 4, 2, 3, 3, 4, 4, 5, 4, 5, 3, 2,
  3, 4, 4, 3, 4, 5, 3, 2, 4, 5, 5, 4, 5, 2, 4, 1,
  1, 2, 2, 3, 2, 3, 3, 4, 2, 3, 3, 4, 3, 4, 4, 3,
  2, 3, 3, 4, 3, 4, 4, 5, 3, 2, 4, 3, 4, 3, 5, 2,
  2, 3, 3, 4, 3, 4, 4, 5, 3, 4, 4, 5, 4, 5, 5, 4,
  3, 4, 4, 3, 4, 5, 5, 4, 4, 3, 5, 2, 5, 4, 2, 1,
  2, 3, 3, 4, 3, 4, 4, 5, 3, 4, 4, 5, 2, 3, 3, 2,
  3, 4, 4, 5, 4, 5, 5, 2, 4, 3, 5, 4, 3, 2, 4, 1,
  3, 4, 4, 5, 4, 5, 3, 4, 4, 5, 5, 2, 3, 4, 2, 1,
  2, 3, 3, 2, 3, 4, 2, 1, 3, 2, 4, 1, 2, 1, 1, 0,
};

static constexpr int8_t kMcTriTable[256][16] = {
  {-1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 0,  3,  8, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 0,  9,  1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 1,  3,  9,  3,  8,  9, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 1, 10,  2, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 0,  3,  8,  1, 10,  2, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 0,  9,  2,  9, 10,  2, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 2,  9, 10,  2,  3,  9,  3,  8,  9, -1, -1, -1, -1, -1, -1, -1},
  { 2, 11,  3, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 0,  2,  8,  2, 11,  8, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 0,  9,  1,  2, 11,  3, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 1,  8,  9,  1,  2,  8,  2, 11,  8, -1, -1, -1, -1, -1, -1, -1},
  { 1, 10,  3, 10, 11,  3, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 0, 11,  8,  0,  1, 11,  1, 10, 11, -1, -1, -1, -1, -1, -1, -1},
  { 0, 10,  3,  0,  9, 10, 10, 11,  3, -1, -1, -1, -1, -1, -1, -1},
  { 8,  9, 11,  9, 10, 11, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 4,  8,  7, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 0,  3,  4,  3,  7,  4, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 0,  9,  1,  4,  8,  7, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 1,  3,  9,  3,  4,  9,  3,  7,  4, -1, -1, -1, -1, -1, -1, -1},
  { 1, 10,  2,  4,  8,  7, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 0,  3,  4,  3,  7,  4,  1, 10,  2, -1, -1, -1, -1, -1, -1, -1},
  { 0,  9,  2,  9, 10,  2,  4,  8,  7, -1, -1, -1, -1, -1, -1, -1},
  { 2,  7, 10,  2,  3,  7,  7,  4, 10,  4,  9, 10, -1, -1, -1, -1},
  { 2, 11,  3,  4,  8,  7, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 0,  7,  4,  0, 11,  7,  0,  2, 11, -1, -1, -1, -1, -1, -1, -1},
  { 0,  9,  1,  2, 11,  3,  4,  8,  7, -1, -1, -1, -1, -1, -1, -1},
  { 1,  2,  9,  2, 11,  9, 11,  7,  9,  7,  4,  9, -1, -1, -1, -1},
  { 1, 10,  3, 10, 11,  3,  4,  8,  7, -1, -1, -1, -1, -1, -1, -1},
  { 0,  1,  4,  1, 10,  4, 10,  7,  4, 10, 11,  7, -1, -1, -1, -1},
  { 0, 10,  3,  0,  9, 10, 10, 11,  3,  4,  8,  7, -1, -1, -1, -1},
  { 4, 10,  7,  4,  9, 10, 10, 11,  7, -1, -1, -1, -1, -1, -1, -1},
  { 4,  5,  9, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 0,  3,  8,  4,  5,  9, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 0,  4,  1,  4,  5,  1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 1,  4,  5,  1,  8,  4,  1,  3,  8, -1, -1, -1, -1, -1, -1, -1},
  { 1, 10,  2,  4,  5,  9, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 0,  3,  8,  1, 10,  2,  4,  5,  9, -1, -1, -1, -1, -1, -1, -1},
  { 0, 10,  2,  0,  5, 10,  0,  4,  5, -1, -1, -1, -1, -1, -1, -1},
  { 2,  3, 10,  3,  8, 10,  8,  4, 10,  4,  5, 10, -1, -1, -1, -1},
  { 2, 11,  3,  4,  5,  9, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 0,  2,  8,  2, 11,  8,  4,  5,  9, -1, -1, -1, -1, -1, -1, -1},
  { 0,  4,  1,  4,  5,  1,  2, 11,  3, -1, -1, -1, -1, -1, -1, -1},
  { 1,  2,  5,  2, 11,  5, 11,  4,  5, 11,  8,  4, -1, -1, -1, -1},
  { 1, 10,  3, 10, 11,  3,  4,  5,  9, -1, -1, -1, -1, -1, -1, -1},
  { 0, 11,  8,  0,  1, 11,  1, 10, 11,  4,  5,  9, -1, -1, -1, -1},
  { 0,  4,  3,  4,  5,  3,  5, 10,  3, 10, 11,  3, -1, -1, -1, -1},
  { 4, 11,  8,  4,  5, 11,  5, 10, 11, -1, -1, -1, -1, -1, -1, -1},
  { 5,  9,  7,  9,  8,  7, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 0,  7,  9,  0,  3,  7,  7,  5,  9, -1, -1, -1, -1, -1, -1, -1},
  { 0,  5,  1,  0,  8,  5,  8,  7,  5, -1, -1, -1, -1, -1, -1, -1},
  { 1,  3,  5,  3,  7,  5, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 1, 10,  2,  5,  9,  7,  9,  8,  7, -1, -1, -1, -1, -1, -1, -1},
  { 0,  7,  9,  0,  3,  7,  7,  5,  9,  1, 10,  2, -1, -1, -1, -1},
  { 0,  8,  2,  8,  7,  2,  7, 10,  2,  7,  5, 10, -1, -1, -1, -1},
  { 2,  7, 10,  2,  3,  7,  7,  5, 10, -1, -1, -1, -1, -1, -1, -1},
  { 2, 11,  3,  5,  9,  7,  9,  8,  7, -1, -1, -1, -1, -1, -1, -1},
  { 0,  2,  9,  2, 11,  9, 11,  7,  9,  7,  5,  9, -1, -1, -1, -1},
  { 0,  5,  1,  0,  8,  5,  8,  7,  5,  2, 11,  3, -1, -1, -1, -1},
  { 1,  2,  5,  2, 11,  5, 11,  7,  5, -1, -1, -1, -1, -1, -1, -1},
  { 1, 10,  3, 10, 11,  3,  5,  9,  7,  9,  8,  7, -1, -1, -1, -1},
  { 0, 11,  9,  0,  1, 11,  1, 10, 11, 11,  7,  9,  7,  5,  9, -1},
  { 0,  5,  3,  0,  8,  5,  8,  7,  5,  5, 10,  3, 10, 11,  3, -1},
  { 5, 10,  7, 10, 11,  7, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 5,  6, 10, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 0,  3,  8,  5,  6, 10, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 0,  9,  1,  5,  6, 10, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 1,  3,  9,  3,  8,  9,  5,  6, 10, -1, -1, -1, -1, -1, -1, -1},
  { 1,  5,  2,  5,  6,  2, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 0,  3,  8,  1,  5,  2,  5,  6,  2, -1, -1, -1, -1, -1, -1, -1},
  { 0,  9,  2,  9,  5,  2,  5,  6,  2, -1, -1, -1, -1, -1, -1, -1},
  { 2,  3,  6,  3,  8,  6,  8,  5,  6,  8,  9,  5, -1, -1, -1, -1},
  { 2, 11,  3,  5,  6, 10, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 0,  2,  8,  2, 11,  8,  5,  6, 10, -1, -1, -1, -1, -1, -1, -1},
  { 0,  9,  1,  2, 11,  3,  5,  6, 10, -1, -1, -1, -1, -1, -1, -1},
  { 1,  8,  9,  1,  2,  8,  2, 11,  8,  5,  6, 10, -1, -1, -1, -1},
  { 1, 11,  3,  1,  6, 11,  1,  5,  6, -1, -1, -1, -1, -1, -1, -1},
  { 0,  5,  8,  0,  1,  5,  5,  6,  8,  6, 11,  8, -1, -1, -1, -1},
  { 0,  9,  3,  9,  5,  3,  5,  6,  3,  6, 11,  3, -1, -1, -1, -1},
  { 5,  8,  9,  5,  6,  8,  6, 11,  8, -1, -1, -1, -1, -1, -1, -1},
  { 4,  8,  7,  5,  6, 10, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 0,  3,  4,  3,  7,  4,  5,  6, 10, -1, -1, -1, -1, -1, -1, -1},
  { 0,  9,  1,  4,  8,  7,  5,  6, 10, -1, -1, -1, -1, -1, -1, -1},
  { 1,  3,  9,  3,  4,  9,  3,  7,  4,  5,  6, 10, -1, -1, -1, -1},
  { 1,  5,  2,  5,  6,  2,  4,  8,  7, -1, -1, -1, -1, -1, -1, -1},
  { 0,  3,  4,  3,  7,  4,  1,  5,  2,  5,  6,  2, -1, -1, -1, -1},
  { 0,  9,  2,  9,  5,  2,  5,  6,  2,  4,  8,  7, -1, -1, -1, -1},
  { 2,  3,  6,  3,  5,  6,  3,  9,  5,  3,  4,  9,  3,  7,  4, -1},
  { 2, 11,  3,  4,  8,  7,  5,  6, 10, -1, -1, -1, -1, -1, -1, -1},
  { 0,  7,  4,  0, 11,  7,  0,  2, 11,  5,  6, 10, -1, -1, -1, -1},
  { 0,  9,  1,  2, 11,  3,  4,  8,  7,  5,  6, 10, -1, -1, -1, -1},
  { 1,  2,  9,  2, 11,  9, 11,  7,  9,  7,  4,  9,  5,  6, 10, -1},
  { 1, 11,  3,  1,  6, 11,  1,  5,  6,  4,  8,  7, -1, -1, -1, -1},
  { 0,  1,  4,  1,  7,  4,  1, 11,  7,  1,  6, 11,  1,  5,  6, -1},
  { 0,  9,  3,  9,  5,  3,  5,  6,  3,  6, 11,  3,  4,  8,  7, -1},
  { 4,  9,  7,  9, 11,  7,  9,  5, 11,  5,  6, 11, -1, -1, -1, -1},
  { 4,  6,  9,  6, 10,  9, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 0,  3,  8,  4,  6,  9,  6, 10,  9, -1, -1, -1, -1, -1, -1, -1},
  { 0,  4,  1,  4, 10,  1,  4,  6, 10, -1, -1, -1, -1, -1, -1, -1},
  { 1,  3, 10,  3,  8, 10,  8,  4, 10,  4,  6, 10, -1, -1, -1, -1},
  { 1,  6,  2,  1,  9,  6,  9,  4,  6, -1, -1, -1, -1, -1, -1, -1},
  { 0,  3,  8,  1,  6,  2,  1,  9,  6,  9,  4,  6, -1, -1, -1, -1},
  { 0,  4,  2,  4,  6,  2, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 2,  3,  6,  3,  8,  6,  8,  4,  6, -1, -1, -1, -1, -1, -1, -1},
  { 2, 11,  3,  4,  6,  9,  6, 10,  9, -1, -1, -1, -1, -1, -1, -1},
  { 0,  2,  8,  2, 11,  8,  4,  6,  9,  6, 10,  9, -1, -1, -1, -1},
  { 0,  4,  1,  4, 10,  1,  4,  6, 10,  2, 11,  3, -1, -1, -1, -1},
  { 1,  8, 10,  1,  2,  8,  2, 11,  8,  8,  4, 10,  4,  6, 10, -1},
  { 1,  9,  3,  9,  4,  3,  4, 11,  3,  4,  6, 11, -1, -1, -1, -1},
  { 0,  6,  8,  0,  1,  6,  1,  9,  6,  9,  4,  6,  6, 11,  8, -1},
  { 0,  4,  3,  4, 11,  3,  4,  6, 11, -1, -1, -1, -1, -1, -1, -1},
  { 4,  6,  8,  6, 11,  8, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 6,  9,  7,  6, 10,  9,  9,  8,  7, -1, -1, -1, -1, -1, -1, -1},
  { 0,  7,  9,  0,  3,  7,  7,  6,  9,  6, 10,  9, -1, -1, -1, -1},
  { 0,  8,  1,  8,  7,  1,  7,  6,  1,  6, 10,  1, -1, -1, -1, -1},
  { 1,  3, 10,  3,  6, 10,  3,  7,  6, -1, -1, -1, -1, -1, -1, -1},
  { 1,  8,  2,  1,  9,  8,  8,  7,  2,  7,  6,  2, -1, -1, -1, -1},
  { 0,  7,  9,  0,  3,  7,  7,  6,  9,  6,  1,  9,  6,  2,  1, -1},
  { 0,  8,  2,  8,  7,  2,  7,  6,  2, -1, -1, -1, -1, -1, -1, -1},
  { 2,  3,  6,  3,  7,  6, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 2, 11,  3,  6,  9,  7,  6, 10,  9,  9,  8,  7, -1, -1, -1, -1},
  { 0,  2,  9,  2, 11,  9, 11,  7,  9,  7,  6,  9,  6, 10,  9, -1},
  { 0,  8,  1,  8,  7,  1,  7,  6,  1,  6, 10,  1,  2, 11,  3, -1},
  { 1,  7, 10,  1,  2,  7,  2, 11,  7,  7,  6, 10, -1, -1, -1, -1},
  { 1,  9,  3,  9, 11,  3,  9,  6, 11,  9,  7,  6,  9,  8,  7, -1},
  { 0,  1,  9,  6, 11,  7, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 0,  6,  3,  0,  8,  6,  8,  7,  6,  6, 11,  3, -1, -1, -1, -1},
  { 6, 11,  7, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 6,  7, 11, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 0,  3,  8,  6,  7, 11, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 0,  9,  1,  6,  7, 11, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 1,  3,  9,  3,  8,  9,  6,  7, 11, -1, -1, -1, -1, -1, -1, -1},
  { 1, 10,  2,  6,  7, 11, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 0,  3,  8,  1, 10,  2,  6,  7, 11, -1, -1, -1, -1, -1, -1, -1},
  { 0,  9,  2,  9, 10,  2,  6,  7, 11, -1, -1, -1, -1, -1, -1, -1},
  { 2,  9, 10,  2,  3,  9,  3,  8,  9,  6,  7, 11, -1, -1, -1, -1},
  { 2,  6,  3,  6,  7,  3, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 0,  2,  8,  2,  7,  8,  2,  6,  7, -1, -1, -1, -1, -1, -1, -1},
  { 0,  9,  1,  2,  6,  3,  6,  7,  3, -1, -1, -1, -1, -1, -1, -1},
  { 1,  6,  9,  1,  2,  6,  6,  7,  9,  7,  8,  9, -1, -1, -1, -1},
  { 1, 10,  3, 10,  6,  3,  6,  7,  3, -1, -1, -1, -1, -1, -1, -1},
  { 0,  1,  8,  1, 10,  8, 10,  6,  8,  6,  7,  8, -1, -1, -1, -1},
  { 0, 10,  3,  0,  9, 10, 10,  6,  3,  6,  7,  3, -1, -1, -1, -1},
  { 6,  9, 10,  6,  7,  9,  7,  8,  9, -1, -1, -1, -1, -1, -1, -1},
  { 4,  8,  6,  8, 11,  6, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 0,  3,  4,  3, 11,  4, 11,  6,  4, -1, -1, -1, -1, -1, -1, -1},
  { 0,  9,  1,  4,  8,  6,  8, 11,  6, -1, -1, -1, -1, -1, -1, -1},
  { 1,  3,  9,  3, 11,  9, 11,  6,  9,  6,  4,  9, -1, -1, -1, -1},
  { 1, 10,  2,  4,  8,  6,  8, 11,  6, -1, -1, -1, -1, -1, -1, -1},
  { 0,  3,  4,  3, 11,  4, 11,  6,  4,  1, 10,  2, -1, -1, -1, -1},
  { 0,  9,  2,  9, 10,  2,  4,  8,  6,  8, 11,  6, -1, -1, -1, -1},
  { 2,  4, 10,  2,  3,  4,  3, 11,  4, 11,  6,  4,  4,  9, 10, -1},
  { 2,  6,  3,  6,  8,  3,  6,  4,  8, -1, -1, -1, -1, -1, -1, -1},
  { 0,  2,  4,  2,  6,  4, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 0,  9,  1,  2,  6,  3,  6,  8,  3,  6,  4,  8, -1, -1, -1, -1},
  { 1,  6,  9,  1,  2,  6,  6,  4,  9, -1, -1, -1, -1, -1, -1, -1},
  { 1, 10,  3, 10,  6,  3,  6,  8,  3,  6,  4,  8, -1, -1, -1, -1},
  { 0,  1,  4,  1, 10,  4, 10,  6,  4, -1, -1, -1, -1, -1, -1, -1},
  { 0, 10,  3,  0,  9, 10, 10,  6,  3,  6,  8,  3,  6,  4,  8, -1},
  { 4,  9,  6,  9, 10,  6, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 4,  5,  9,  6,  7, 11, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 0,  3,  8,  4,  5,  9,  6,  7, 11, -1, -1, -1, -1, -1, -1, -1},
  { 0,  4,  1,  4,  5,  1,  6,  7, 11, -1, -1, -1, -1, -1, -1, -1},
  { 1,  4,  5,  1,  8,  4,  1,  3,  8,  6,  7, 11, -1, -1, -1, -1},
  { 1, 10,  2,  4,  5,  9,  6,  7, 11, -1, -1, -1, -1, -1, -1, -1},
  { 0,  3,  8,  1, 10,  2,  4,  5,  9,  6,  7, 11, -1, -1, -1, -1},
  { 0, 10,  2,  0,  5, 10,  0,  4,  5,  6,  7, 11, -1, -1, -1, -1},
  { 2,  3, 10,  3,  8, 10,  8,  4, 10,  4,  5, 10,  6,  7, 11, -1},
  { 2,  6,  3,  6,  7,  3,  4,  5,  9, -1, -1, -1, -1, -1, -1, -1},
  { 0,  2,  8,  2,  7,  8,  2,  6,  7,  4,  5,  9, -1, -1, -1, -1},
  { 0,  4,  1,  4,  5,  1,  2,  6,  3,  6,  7,  3, -1, -1, -1, -1},
  { 1,  2,  5,  2,  4,  5,  2,  8,  4,  2,  7,  8,  2,  6,  7, -1},
  { 1, 10,  3, 10,  6,  3,  6,  7,  3,  4,  5,  9, -1, -1, -1, -1},
  { 0,  1,  8,  1, 10,  8, 10,  6,  8,  6,  7,  8,  4,  5,  9, -1},
  { 0,  4,  3,  4,  5,  3,  5, 10,  3, 10,  6,  3,  6,  7,  3, -1},
  { 4,  5,  8,  5, 10,  8, 10,  6,  8,  6,  7,  8, -1, -1, -1, -1},
  { 5,  8,  6,  5,  9,  8,  8, 11,  6, -1, -1, -1, -1, -1, -1, -1},
  { 0,  3,  9,  3, 11,  9, 11,  6,  9,  6,  5,  9, -1, -1, -1, -1},
  { 0, 11,  1,  0,  8, 11, 11,  6,  1,  6,  5,  1, -1, -1, -1, -1},
  { 1,  6,  5,  1, 11,  6,  1,  3, 11, -1, -1, -1, -1, -1, -1, -1},
  { 1, 10,  2,  5,  8,  6,  5,  9,  8,  8, 11,  6, -1, -1, -1, -1},
  { 0,  3,  9,  3, 11,  9, 11,  6,  9,  6,  5,  9,  1, 10,  2, -1},
  { 0,  8,  2,  8, 10,  2,  8,  5, 10,  8,  6,  5,  8, 11,  6, -1},
  { 2,  3, 10,  3,  5, 10,  3, 11,  5, 11,  6,  5, -1, -1, -1, -1},
  { 2,  6,  3,  6,  5,  3,  5,  9,  3,  9,  8,  3, -1, -1, -1, -1},
  { 0,  2,  9,  2,  5,  9,  2,  6,  5, -1, -1, -1, -1, -1, -1, -1},
  { 0,  6,  1,  0,  8,  6,  8,  3,  6,  3,  2,  6,  6,  5,  1, -1},
  { 1,  2,  5,  2,  6,  5, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 1, 10,  3, 10,  6,  3,  6,  5,  3,  5,  9,  3,  9,  8,  3, -1},
  { 0,  6,  9,  0,  1,  6,  1, 10,  6,  6,  5,  9, -1, -1, -1, -1},
  { 0,  8,  3,  5, 10,  6, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 5, 10,  6, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 5,  7, 10,  7, 11, 10, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 0,  3,  8,  5,  7, 10,  7, 11, 10, -1, -1, -1, -1, -1, -1, -1},
  { 0,  9,  1,  5,  7, 10,  7, 11, 10, -1, -1, -1, -1, -1, -1, -1},
  { 1,  3,  9,  3,  8,  9,  5,  7, 10,  7, 11, 10, -1, -1, -1, -1},
  { 1,  5,  2,  5, 11,  2,  5,  7, 11, -1, -1, -1, -1, -1, -1, -1},
  { 0,  3,  8,  1,  5,  2,  5, 11,  2,  5,  7, 11, -1, -1, -1, -1},
  { 0,  9,  2,  9,  5,  2,  5, 11,  2,  5,  7, 11, -1, -1, -1, -1},
  { 2,  9, 11,  2,  3,  9,  3,  8,  9,  9,  5, 11,  5,  7, 11, -1},
  { 2,  7,  3,  2, 10,  7, 10,  5,  7, -1, -1, -1, -1, -1, -1, -1},
  { 0,  2,  8,  2, 10,  8, 10,  5,  8,  5,  7,  8, -1, -1, -1, -1},
  { 0,  9,  1,  2,  7,  3,  2, 10,  7, 10,  5,  7, -1, -1, -1, -1},
  { 1,  7,  9,  1,  2,  7,  2, 10,  7, 10,  5,  7,  7,  8,  9, -1},
  { 1,  5,  3,  5,  7,  3, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 0,  5,  8,  0,  1,  5,  5,  7,  8, -1, -1, -1, -1, -1, -1, -1},
  { 0,  7,  3,  0,  9,  7,  9,  5,  7, -1, -1, -1, -1, -1, -1, -1},
  { 5,  7,  9,  7,  8,  9, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 4, 11,  5,  4,  8, 11, 11, 10,  5, -1, -1, -1, -1, -1, -1, -1},
  { 0,  3,  4,  3, 11,  4, 11,  5,  4, 11, 10,  5, -1, -1, -1, -1},
  { 0,  9,  1,  4, 11,  5,  4,  8, 11, 11, 10,  5, -1, -1, -1, -1},
  { 1,  3,  9,  3, 11,  9, 11,  4,  9, 11,  5,  4, 11, 10,  5, -1},
  { 1,  5,  2,  5,  4,  2,  4,  8,  2,  8, 11,  2, -1, -1, -1, -1},
  { 0,  3,  4,  3, 11,  4, 11,  2,  4,  2,  1,  4,  1,  5,  4, -1},
  { 0,  9,  2,  9,  5,  2,  5,  4,  2,  4,  8,  2,  8, 11,  2, -1},
  { 2,  3, 11,  4,  9,  5, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 2, 10,  3, 10,  5,  3,  5,  4,  3,  4,  8,  3, -1, -1, -1, -1},
  { 0,  5,  4,  0, 10,  5,  0,  2, 10, -1, -1, -1, -1, -1, -1, -1},
  { 0,  9,  1,  2, 10,  3, 10,  5,  3,  5,  4,  3,  4,  8,  3, -1},
  { 1,  2,  9,  2,  4,  9,  2, 10,  4, 10,  5,  4, -1, -1, -1, -1},
  { 1,  8,  3,  1,  4,  8,  1,  5,  4, -1, -1, -1, -1, -1, -1, -1},
  { 0,  1,  4,  1,  5,  4, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 0,  9,  3,  9,  5,  3,  5,  4,  3,  4,  8,  3, -1, -1, -1, -1},
  { 4,  9,  5, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 4, 10,  9,  4,  7, 10,  7, 11, 10, -1, -1, -1, -1, -1, -1, -1},
  { 0,  3,  8,  4, 10,  9,  4,  7, 10,  7, 11, 10, -1, -1, -1, -1},
  { 0,  4,  1,  4,  7,  1,  7, 11,  1, 11, 10,  1, -1, -1, -1, -1},
  { 1,  3, 10,  3,  8, 10,  8,  4, 10,  4,  7, 10,  7, 11, 10, -1},
  { 1,  9,  2,  9,  4,  2,  4,  7,  2,  7, 11,  2, -1, -1, -1, -1},
  { 0,  3,  8,  1,  9,  2,  9,  4,  2,  4,  7,  2,  7, 11,  2, -1},
  { 0, 11,  2,  0,  7, 11,  0,  4,  7, -1, -1, -1, -1, -1, -1, -1},
  { 2,  4, 11,  2,  3,  4,  3,  8,  4,  4,  7, 11, -1, -1, -1, -1},
  { 2,  9,  3,  2, 10,  9,  9,  4,  3,  4,  7,  3, -1, -1, -1, -1},
  { 0,  2,  8,  2, 10,  8, 10,  7,  8, 10,  4,  7, 10,  9,  4, -1},
  { 0,  4,  1,  4,  7,  1,  7, 10,  1,  7,  2, 10,  7,  3,  2, -1},
  { 1,  2, 10,  4,  7,  8, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 1,  9,  3,  9,  4,  3,  4,  7,  3, -1, -1, -1, -1, -1, -1, -1},
  { 0,  1,  8,  1,  7,  8,  1,  9,  7,  9,  4,  7, -1, -1, -1, -1},
  { 0,  4,  3,  4,  7,  3, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 4,  7,  8, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 8, 11,  9, 11, 10,  9, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 0, 10,  9,  0,  3, 10,  3, 11, 10, -1, -1, -1, -1, -1, -1, -1},
  { 0, 11,  1,  0,  8, 11, 11, 10,  1, -1, -1, -1, -1, -1, -1, -1},
  { 1,  3, 10,  3, 11, 10, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 1,  8,  2,  1,  9,  8,  8, 11,  2, -1, -1, -1, -1, -1, -1, -1},
  { 0,  3,  9,  3, 11,  9, 11,  2,  9,  2,  1,  9, -1, -1, -1, -1},
  { 0,  8,  2,  8, 11,  2, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 2,  3, 11, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 2,  9,  3,  2, 10,  9,  9,  8,  3, -1, -1, -1, -1, -1, -1, -1},
  { 0,  2,  9,  2, 10,  9, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 0,  8,  1,  8, 10,  1,  8,  3, 10,  3,  2, 10, -1, -1, -1, -1},
  { 1,  2, 10, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 1,  9,  3,  9,  8,  3, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 0,  1,  9, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  { 0,  8,  3, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
  {-1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1},
};

/* Canonical edge owner offset (dx, dy, dz, axis) for the 12 edges of cell (ix, iy, iz). */
static constexpr int8_t kMcEdgeOwner[12][4] = {
  {0, 0, 0, 0}, {1, 0, 0, 1}, {0, 1, 0, 0}, {0, 0, 0, 1},
  {0, 0, 1, 0}, {1, 0, 1, 1}, {0, 1, 1, 0}, {0, 0, 1, 1},
  {0, 0, 0, 2}, {1, 0, 0, 2}, {1, 1, 0, 2}, {0, 1, 0, 2},
};

static inline float field_at(const float *field,
                             int32_t ix,
                             int32_t iy,
                             int32_t iz,
                             int32_t nx,
                             int32_t ny,
                             int32_t nz)
{
  const int32_t cx = std::max<int32_t>(0, std::min<int32_t>(nx - 1, ix));
  const int32_t cy = std::max<int32_t>(0, std::min<int32_t>(ny - 1, iy));
  const int32_t cz = std::max<int32_t>(0, std::min<int32_t>(nz - 1, iz));
  return field[(size_t(cz) * size_t(ny) + size_t(cy)) * size_t(nx) + size_t(cx)];
}

static inline void field_grad_at(const float *field,
                                 int32_t ix,
                                 int32_t iy,
                                 int32_t iz,
                                 int32_t nx,
                                 int32_t ny,
                                 int32_t nz,
                                 float inv_dx,
                                 float inv_dy,
                                 float inv_dz,
                                 float &gx,
                                 float &gy,
                                 float &gz)
{
  const int32_t xm = std::max<int32_t>(0, ix - 1);
  const int32_t xp = std::min<int32_t>(nx - 1, ix + 1);
  const int32_t ym = std::max<int32_t>(0, iy - 1);
  const int32_t yp = std::min<int32_t>(ny - 1, iy + 1);
  const int32_t zm = std::max<int32_t>(0, iz - 1);
  const int32_t zp = std::min<int32_t>(nz - 1, iz + 1);
  const size_t stride_y = size_t(nx);
  const size_t stride_z = size_t(nx) * size_t(ny);
  const float sx = float(xp - xm);
  const float sy = float(yp - ym);
  const float sz = float(zp - zm);
  gx = (sx > 0.0f) ? ((field[size_t(iz) * stride_z + size_t(iy) * stride_y + size_t(xp)] -
                       field[size_t(iz) * stride_z + size_t(iy) * stride_y + size_t(xm)]) *
                      (inv_dx / sx))
                   : 0.0f;
  gy = (sy > 0.0f) ? ((field[size_t(iz) * stride_z + size_t(yp) * stride_y + size_t(ix)] -
                       field[size_t(iz) * stride_z + size_t(ym) * stride_y + size_t(ix)]) *
                      (inv_dy / sy))
                   : 0.0f;
  gz = (sz > 0.0f) ? ((field[size_t(zp) * stride_z + size_t(iy) * stride_y + size_t(ix)] -
                       field[size_t(zm) * stride_z + size_t(iy) * stride_y + size_t(ix)]) *
                      (inv_dz / sz))
                   : 0.0f;
}

static inline float catmull_rom(float fm1, float f0, float f1, float f2, float t)
{
  const float t2 = t * t;
  const float t3 = t2 * t;
  return 0.5f * ((2.0f * f0) + (-fm1 + f1) * t +
                 (2.0f * fm1 - 5.0f * f0 + 4.0f * f1 - f2) * t2 +
                 (-fm1 + 3.0f * f0 - 3.0f * f1 + f2) * t3);
}

/* ==================== MARS-07: SANDBOXED RPN JIT ==================== */

static inline float rpn_hash2i(int32_t x, int32_t y)
{
  uint32_t h = uint32_t(x) * 374761393u + uint32_t(y) * 668265263u;
  h = (h ^ (h >> 13u)) * 1274126177u;
  h = h ^ (h >> 16u);
  return float(h & 0x00FFFFFFu) * (1.0f / 16777216.0f);
}

static inline float rpn_value_noise2d(float x, float y)
{
  if (!std::isfinite(x) || !std::isfinite(y)) return 0.0f;
  x = clampf(x, -1e6f, 1e6f);
  y = clampf(y, -1e6f, 1e6f);
  const float fx_fl = std::floor(x);
  const float fy_fl = std::floor(y);
  const int32_t ix = int32_t(fx_fl);
  const int32_t iy = int32_t(fy_fl);
  const float fx = x - fx_fl;
  const float fy = y - fy_fl;
  const float ux = fx * fx * (3.0f - 2.0f * fx);
  const float uy = fy * fy * (3.0f - 2.0f * fy);
  const float n00 = rpn_hash2i(ix, iy);
  const float n10 = rpn_hash2i(ix + 1, iy);
  const float n01 = rpn_hash2i(ix, iy + 1);
  const float n11 = rpn_hash2i(ix + 1, iy + 1);
  const float nx0 = n00 + ux * (n10 - n00);
  const float nx1 = n01 + ux * (n11 - n01);
  return nx0 + uy * (nx1 - nx0);
}

static inline float rpn_fbm2d(float x, float y)
{
  float sum = 0.0f;
  float amp = 0.5f;
  float freq = 1.0f;
  for (int32_t oct = 0; oct < 4; ++oct) {
    sum += amp * rpn_value_noise2d(x * freq, y * freq);
    freq *= 2.0f;
    amp *= 0.5f;
  }
  return sum;
}

static inline float rpn_safe_pow(float a, float b)
{
  if (!std::isfinite(a) || !std::isfinite(b)) return 0.0f;
  if (a == 0.0f) return (b == 0.0f) ? 1.0f : 0.0f;
  if (a > 0.0f) {
    const float r = std::pow(a, b);
    return std::isfinite(r) ? r : 0.0f;
  }
  const float rb = std::round(b);
  if (std::fabs(b - rb) < 1e-5f) {
    const float r = std::pow(std::fabs(a), rb);
    if (!std::isfinite(r)) return 0.0f;
    const int32_t ib = int32_t(rb);
    return (ib & 1) ? -r : r;
  }
  return 0.0f;
}

static inline float eval_rpn_prog(const AngeloMarsRpnInstr *prog,
                                  int32_t len,
                                  float u,
                                  float v,
                                  float x,
                                  float y,
                                  float fi,
                                  float fj,
                                  float fallback_val)
{
  if (len <= 0 || !prog) {
    return fallback_val;
  }
  float stk[32];
  int32_t sp = 0;
  for (int32_t k = 0; k < len; ++k) {
    const AngeloMarsRpnInstr &ins = prog[k];
    const int32_t op = ins.op;
    if (op <= 6) {
      float val = 0.0f;
      switch (op) {
        case ANGELO_MARS_RPN_PUSH_IMM: val = ins.imm; break;
        case ANGELO_MARS_RPN_PUSH_U: val = u; break;
        case ANGELO_MARS_RPN_PUSH_V: val = v; break;
        case ANGELO_MARS_RPN_PUSH_X: val = x; break;
        case ANGELO_MARS_RPN_PUSH_Y: val = y; break;
        case ANGELO_MARS_RPN_PUSH_I: val = fi; break;
        case ANGELO_MARS_RPN_PUSH_J: val = fj; break;
        default: val = 0.0f; break;
      }
      if (sp < 32) stk[sp++] = val;
      else stk[31] = val;
    }
    else if (op >= 10 && op <= 17) {
      const float b = (sp > 0) ? stk[--sp] : 0.0f;
      const float a = (sp > 0) ? stk[--sp] : 0.0f;
      float r = 0.0f;
      switch (op) {
        case ANGELO_MARS_RPN_ADD: r = a + b; break;
        case ANGELO_MARS_RPN_SUB: r = a - b; break;
        case ANGELO_MARS_RPN_MUL: r = a * b; break;
        case ANGELO_MARS_RPN_DIV: r = (std::fabs(b) > 1e-12f) ? (a / b) : 0.0f; break;
        case ANGELO_MARS_RPN_POW: r = rpn_safe_pow(a, b); break;
        case ANGELO_MARS_RPN_MOD: r = (std::fabs(b) > 1e-12f) ? std::fmod(a, b) : 0.0f; break;
        case ANGELO_MARS_RPN_MIN: r = std::min(a, b); break;
        case ANGELO_MARS_RPN_MAX: r = std::max(a, b); break;
        default: r = 0.0f; break;
      }
      if (!std::isfinite(r)) r = 0.0f;
      if (sp < 32) stk[sp++] = r;
      else stk[31] = r;
    }
    else if (op >= 20 && op <= 29) {
      const float a = (sp > 0) ? stk[--sp] : 0.0f;
      float r = 0.0f;
      switch (op) {
        case ANGELO_MARS_RPN_NEG: r = -a; break;
        case ANGELO_MARS_RPN_ABS: r = std::fabs(a); break;
        case ANGELO_MARS_RPN_SIN: r = std::sin(a); break;
        case ANGELO_MARS_RPN_COS: r = std::cos(a); break;
        case ANGELO_MARS_RPN_TAN: r = std::tan(a); break;
        case ANGELO_MARS_RPN_SQRT: r = (a > 0.0f) ? std::sqrt(a) : 0.0f; break;
        case ANGELO_MARS_RPN_EXP: r = std::exp(clampf(a, -80.0f, 80.0f)); break;
        case ANGELO_MARS_RPN_LOG: r = (a > 1e-30f) ? std::log(a) : 0.0f; break;
        case ANGELO_MARS_RPN_FLOOR: r = std::floor(a); break;
        case ANGELO_MARS_RPN_CLAMP01: r = clamp01(a); break;
        default: r = 0.0f; break;
      }
      if (!std::isfinite(r)) r = 0.0f;
      if (sp < 32) stk[sp++] = r;
      else stk[31] = r;
    }
    else if (op == ANGELO_MARS_RPN_VALUE_NOISE2D || op == ANGELO_MARS_RPN_FBM2D) {
      const float ny = (sp > 0) ? stk[--sp] : 0.0f;
      const float nx = (sp > 0) ? stk[--sp] : 0.0f;
      float r = (op == ANGELO_MARS_RPN_VALUE_NOISE2D) ? rpn_value_noise2d(nx, ny) : rpn_fbm2d(nx, ny);
      if (!std::isfinite(r)) r = 0.0f;
      if (sp < 32) stk[sp++] = r;
      else stk[31] = r;
    }
  }
  const float out = (sp > 0) ? stk[sp - 1] : fallback_val;
  return std::isfinite(out) ? out : 0.0f;
}

static int32_t rpn_eval_grid_cpu(const AngeloMarsRpnInstr *prog_x,
                                 int32_t len_x,
                                 const AngeloMarsRpnInstr *prog_y,
                                 int32_t len_y,
                                 const AngeloMarsRpnInstr *prog_z,
                                 int32_t len_z,
                                 int32_t nu,
                                 int32_t nv,
                                 float u0,
                                 float u1,
                                 float v0,
                                 float v1,
                                 float *out_xyz)
{
  const float du = (nu > 1) ? ((u1 - u0) / float(nu - 1)) : 0.0f;
  const float dv = (nv > 1) ? ((v1 - v0) / float(nv - 1)) : 0.0f;

  angelo_gpu_sim::parallel_for(
      nv,
      [&](int32_t r0, int32_t r1) {
        for (int32_t iv = r0; iv < r1; ++iv) {
          const float fj = float(iv);
          const float v = v0 + fj * dv;
          float *row = out_xyz + size_t(iv) * size_t(nu) * 3u;
          for (int32_t iu = 0; iu < nu; ++iu) {
            const float fi = float(iu);
            const float u = u0 + fi * du;
            const float x = (len_x > 0) ? eval_rpn_prog(prog_x, len_x, u, v, u, v, fi, fj, u) : u;
            const float y = (len_y > 0) ? eval_rpn_prog(prog_y, len_y, u, v, x, v, fi, fj, v) : v;
            const float z = (len_z > 0) ? eval_rpn_prog(prog_z, len_z, u, v, x, y, fi, fj, 0.0f) : 0.0f;
            row[iu * 3 + 0] = x;
            row[iu * 3 + 1] = y;
            row[iu * 3 + 2] = z;
          }
        }
      },
      4);

  return ANGELO_GPUSIM_BACKEND_CPU;
}

}  // namespace

/* ==================== PUBLIC C-ABI EXPORTS ==================== */

extern "C" {

ANGELO_GPUSIM_API int32_t angelo_mars_sdf_eval_grid(const AngeloMarsSdfOp *ops,
                                                    int32_t num_ops,
                                                    const float bmin[3],
                                                    const float bmax[3],
                                                    int32_t nx,
                                                    int32_t ny,
                                                    int32_t nz,
                                                    float *out_field,
                                                    int32_t backend)
{
  if (!ops || !bmin || !bmax || !out_field || num_ops < 1 || num_ops > kMaxSdfOps ||
      nx < 1 || ny < 1 || nz < 1 || nx > 512 || ny > 512 || nz > 512)
  {
    return -1;
  }
  const int64_t total_vox = int64_t(nx) * int64_t(ny) * int64_t(nz);
  if (total_vox <= 0 || total_vox > 134217728LL) {
    return -1;
  }

#ifdef __APPLE__
  const bool allow_auto_metal = (total_vox >= 16384LL);
  if ((backend == ANGELO_GPUSIM_BACKEND_AUTO && allow_auto_metal) ||
      backend == ANGELO_GPUSIM_BACKEND_METAL)
  {
    void *mtl_buf = nullptr;
    int64_t mtl_off = 0;
    lookup_metal_heap_buffer(out_field, size_t(total_vox) * sizeof(float), &mtl_buf, &mtl_off);
    const int32_t rc = angelo_mars_metal_sdf_eval_grid(
        ops, num_ops, bmin, bmax, nx, ny, nz, out_field, mtl_buf, mtl_off);
    if (mtl_buf) {
      angelo_mars_metal_heap_free(mtl_buf);
    }
    if (rc > 0) {
      return rc;
    }
    if (backend == ANGELO_GPUSIM_BACKEND_METAL) {
      return rc;
    }
  }
#endif

#ifdef ANGELO_GPUSIM_HAS_CUDA
  /* Discrete PCIe CUDA wins over multi-core C++17 CPU once voxel volume offsets H2D/D2H latency. */
  const bool allow_auto_cuda = (total_vox >= 524288LL);
  if ((backend == ANGELO_GPUSIM_BACKEND_AUTO && allow_auto_cuda) ||
      backend == ANGELO_GPUSIM_BACKEND_CUDA)
  {
    const int32_t rc = angelo_mars_cuda_sdf_eval_grid(
        ops, num_ops, bmin, bmax, nx, ny, nz, out_field);
    if (rc > 0) {
      return rc;
    }
    if (backend == ANGELO_GPUSIM_BACKEND_CUDA) {
      return rc;
    }
  }
#endif

  if (backend == ANGELO_GPUSIM_BACKEND_METAL || backend == ANGELO_GPUSIM_BACKEND_CUDA) {
    return -20;
  }

  return sdf_eval_grid_cpu(ops, num_ops, bmin, bmax, nx, ny, nz, out_field);
}

ANGELO_GPUSIM_API int32_t angelo_mars_marching_cubes(const float *field,
                                                     const float bmin[3],
                                                     const float bmax[3],
                                                     int32_t nx,
                                                     int32_t ny,
                                                     int32_t nz,
                                                     float iso,
                                                     int32_t qef_snap,
                                                     int32_t max_verts,
                                                     int32_t max_tris,
                                                     float *out_verts,
                                                     int32_t *out_tris,
                                                     float *out_normals,
                                                     int32_t *out_num_verts,
                                                     int32_t *out_num_tris)
{
  if (!field || !bmin || !bmax || !out_verts || !out_tris || !out_num_verts || !out_num_tris ||
      nx < 2 || ny < 2 || nz < 2 || nx > 512 || ny > 512 || nz > 512 ||
      max_verts < 0 || max_tris < 0)
  {
    return -1;
  }

  *out_num_verts = 0;
  *out_num_tris = 0;

  const int32_t cx = nx - 1;
  const int32_t cy = ny - 1;
  const int32_t cz = nz - 1;
  const size_t stride_y = size_t(nx);
  const size_t stride_z = size_t(nx) * size_t(ny);

  const float dx = (bmax[0] - bmin[0]) / float(cx);
  const float dy = (bmax[1] - bmin[1]) / float(cy);
  const float dz = (bmax[2] - bmin[2]) / float(cz);
  const float inv_dx = (std::fabs(dx) > 1e-12f) ? (1.0f / dx) : 0.0f;
  const float inv_dy = (std::fabs(dy) > 1e-12f) ? (1.0f / dy) : 0.0f;
  const float inv_dz = (std::fabs(dz) > 1e-12f) ? (1.0f / dz) : 0.0f;

  /* Pass 1: Parallel per-Z-slice count of active crossing edges & emitted triangles. */
  std::vector<int32_t> slice_verts(size_t(nz), 0);
  std::vector<int32_t> slice_tris(size_t(cz), 0);

  angelo_gpu_sim::parallel_for(
      nz,
      [&](int32_t z0, int32_t z1) {
        for (int32_t iz = z0; iz < z1; ++iz) {
          int32_t vc = 0;
          int32_t tc = 0;
          const bool has_z1 = (iz < cz);
          const float *fz0 = field + size_t(iz) * stride_z;
          const float *fz1 = has_z1 ? (fz0 + stride_z) : nullptr;

          for (int32_t iy = 0; iy < ny; ++iy) {
            const bool has_y1 = (iy < cy);
            const float *r00 = fz0 + size_t(iy) * stride_y;
            const float *r01 = has_y1 ? (r00 + stride_y) : nullptr;
            const float *r10 = has_z1 ? (fz1 + size_t(iy) * stride_y) : nullptr;
            const float *r11 = (has_z1 && has_y1) ? (r10 + stride_y) : nullptr;

            for (int32_t ix = 0; ix < nx; ++ix) {
              const bool b0 = (r00[ix] < iso);
              const bool has_x1 = (ix < cx);
              if (has_x1 && (b0 != (r00[ix + 1] < iso))) {
                ++vc;
              }
              if (has_y1 && (b0 != (r01[ix] < iso))) {
                ++vc;
              }
              if (has_z1 && (b0 != (r10[ix] < iso))) {
                ++vc;
              }
              if (has_x1 && has_y1 && has_z1) {
                uint32_t mask = 0u;
                if (b0) mask |= 1u;
                if (r00[ix + 1] < iso) mask |= 2u;
                if (r01[ix + 1] < iso) mask |= 4u;
                if (r01[ix] < iso) mask |= 8u;
                if (r10[ix] < iso) mask |= 16u;
                if (r10[ix + 1] < iso) mask |= 32u;
                if (r11[ix + 1] < iso) mask |= 64u;
                if (r11[ix] < iso) mask |= 128u;
                tc += int32_t(kMcTriCount[mask]);
              }
            }
          }
          slice_verts[size_t(iz)] = vc;
          if (has_z1) {
            slice_tris[size_t(iz)] = tc;
          }
        }
      },
      1);

  std::vector<int32_t> vert_off(size_t(nz) + 1u, 0);
  for (int32_t iz = 0; iz < nz; ++iz) {
    vert_off[size_t(iz) + 1u] = vert_off[size_t(iz)] + slice_verts[size_t(iz)];
  }
  std::vector<int32_t> tri_off(size_t(cz) + 1u, 0);
  for (int32_t iz = 0; iz < cz; ++iz) {
    tri_off[size_t(iz) + 1u] = tri_off[size_t(iz)] + slice_tris[size_t(iz)];
  }

  const int32_t total_verts = vert_off[size_t(nz)];
  const int32_t total_tris = tri_off[size_t(cz)];
  *out_num_verts = total_verts;
  *out_num_tris = total_tris;

  if (total_verts == 0 || total_tris == 0) {
    return 0;
  }
  if (total_verts > max_verts || total_tris > max_tris) {
    return -2;
  }

  /* Uninitialized flat edge-to-vertex lookup: Pass 2 writes every active edge,
   * Pass 3 only reads active edges referenced by kMcTriTable[mask]. */
  const size_t total_grid_nodes = size_t(nx) * size_t(ny) * size_t(nz);
  std::vector<int32_t> edge_vid(total_grid_nodes * 3u);

  const float bx0 = bmin[0];
  const float by0 = bmin[1];
  const float bz0 = bmin[2];
  const bool do_snap = (qef_snap != 0);
  const bool need_grad = (do_snap || out_normals != nullptr);

  /* Pass 2: Parallel per-Z-slice active-edge vertex computation + optional QEF/Newton snap & normals. */
  angelo_gpu_sim::parallel_for(
      nz,
      [&](int32_t z0, int32_t z1) {
        for (int32_t iz = z0; iz < z1; ++iz) {
          if (slice_verts[size_t(iz)] == 0) {
            continue;
          }
          int32_t vcur = vert_off[size_t(iz)];
          const bool has_z1 = (iz < cz);
          const float *fz0 = field + size_t(iz) * stride_z;
          const float *fz1 = has_z1 ? (fz0 + stride_z) : nullptr;
          const float pz_base = bz0 + float(iz) * dz;

          auto emit_edge_vert = [&](int32_t ix, int32_t iy, int32_t axis, float v0, float v1) {
            const float denom = v1 - v0;
            const float t = (std::fabs(denom) > 1e-12f)
                                ? clampf((iso - v0) / denom, 1e-4f, 1.0f - 1e-4f)
                                : 0.5f;
            float px = bx0 + float(ix) * dx;
            float py = by0 + float(iy) * dy;
            float pz = pz_base;
            int32_t ix1 = ix;
            int32_t iy1 = iy;
            int32_t iz1 = iz;
            if (axis == 0) {
              px += t * dx;
              ix1 = ix + 1;
            }
            else if (axis == 1) {
              py += t * dy;
              iy1 = iy + 1;
            }
            else {
              pz += t * dz;
              iz1 = iz + 1;
            }

            float gx = 0.0f;
            float gy = 0.0f;
            float gz = 1.0f;
            if (need_grad) {
              float g0x, g0y, g0z, g1x, g1y, g1z;
              field_grad_at(field, ix, iy, iz, nx, ny, nz, inv_dx, inv_dy, inv_dz, g0x, g0y, g0z);
              field_grad_at(field, ix1, iy1, iz1, nx, ny, nz, inv_dx, inv_dy, inv_dz, g1x, g1y, g1z);
              gx = g0x + t * (g1x - g0x);
              gy = g0y + t * (g1y - g0y);
              gz = g0z + t * (g1z - g0z);

              if (do_snap) {
                float fm1 = v0;
                float f2 = v1;
                if (axis == 0) {
                  fm1 = field_at(field, ix - 1, iy, iz, nx, ny, nz);
                  f2 = field_at(field, ix + 2, iy, iz, nx, ny, nz);
                }
                else if (axis == 1) {
                  fm1 = field_at(field, ix, iy - 1, iz, nx, ny, nz);
                  f2 = field_at(field, ix, iy + 2, iz, nx, ny, nz);
                }
                else {
                  fm1 = field_at(field, ix, iy, iz - 1, nx, ny, nz);
                  f2 = field_at(field, ix, iy, iz + 2, nx, ny, nz);
                }
                const float f_cubic = catmull_rom(fm1, v0, v1, f2, t);
                const float df = f_cubic - iso;
                const float g2 = gx * gx + gy * gy + gz * gz;
                if (g2 > 1e-8f) {
                  const float scale = -df / g2;
                  const float lim_x = 0.35f * std::fabs(dx);
                  const float lim_y = 0.35f * std::fabs(dy);
                  const float lim_z = 0.35f * std::fabs(dz);
                  px += clampf(scale * gx, -lim_x, lim_x);
                  py += clampf(scale * gy, -lim_y, lim_y);
                  pz += clampf(scale * gz, -lim_z, lim_z);
                }
              }
            }

            const size_t node_idx = size_t(iz) * stride_z + size_t(iy) * stride_y + size_t(ix);
            edge_vid[node_idx * 3u + size_t(axis)] = vcur;

            const size_t vo = size_t(vcur) * 3u;
            out_verts[vo + 0u] = px;
            out_verts[vo + 1u] = py;
            out_verts[vo + 2u] = pz;

            if (out_normals) {
              const float glen = std::sqrt(gx * gx + gy * gy + gz * gz);
              if (glen > 1e-10f) {
                const float inv_g = 1.0f / glen;
                out_normals[vo + 0u] = gx * inv_g;
                out_normals[vo + 1u] = gy * inv_g;
                out_normals[vo + 2u] = gz * inv_g;
              }
              else {
                out_normals[vo + 0u] = 0.0f;
                out_normals[vo + 1u] = 0.0f;
                out_normals[vo + 2u] = 1.0f;
              }
            }
            ++vcur;
          };

          for (int32_t iy = 0; iy < ny; ++iy) {
            const bool has_y1 = (iy < cy);
            const float *r00 = fz0 + size_t(iy) * stride_y;
            const float *r01 = has_y1 ? (r00 + stride_y) : nullptr;
            const float *r10 = has_z1 ? (fz1 + size_t(iy) * stride_y) : nullptr;

            for (int32_t ix = 0; ix < nx; ++ix) {
              const float v0 = r00[ix];
              const bool b0 = (v0 < iso);
              if (ix < cx) {
                const float v1 = r00[ix + 1];
                if (b0 != (v1 < iso)) {
                  emit_edge_vert(ix, iy, 0, v0, v1);
                }
              }
              if (has_y1) {
                const float v1 = r01[ix];
                if (b0 != (v1 < iso)) {
                  emit_edge_vert(ix, iy, 1, v0, v1);
                }
              }
              if (has_z1) {
                const float v1 = r10[ix];
                if (b0 != (v1 < iso)) {
                  emit_edge_vert(ix, iy, 2, v0, v1);
                }
              }
            }
          }
        }
      },
      1);

  /* Pass 3: Parallel per-Z-slice lock-free indexed triangle emission. */
  angelo_gpu_sim::parallel_for(
      cz,
      [&](int32_t z0, int32_t z1) {
        for (int32_t iz = z0; iz < z1; ++iz) {
          if (slice_tris[size_t(iz)] == 0) {
            continue;
          }
          int32_t tcur = tri_off[size_t(iz)];
          const float *fz0 = field + size_t(iz) * stride_z;
          const float *fz1 = fz0 + stride_z;

          for (int32_t iy = 0; iy < cy; ++iy) {
            const float *r00 = fz0 + size_t(iy) * stride_y;
            const float *r01 = r00 + stride_y;
            const float *r10 = fz1 + size_t(iy) * stride_y;
            const float *r11 = r10 + stride_y;

            for (int32_t ix = 0; ix < cx; ++ix) {
              uint32_t mask = 0u;
              if (r00[ix] < iso) mask |= 1u;
              if (r00[ix + 1] < iso) mask |= 2u;
              if (r01[ix + 1] < iso) mask |= 4u;
              if (r01[ix] < iso) mask |= 8u;
              if (r10[ix] < iso) mask |= 16u;
              if (r10[ix + 1] < iso) mask |= 32u;
              if (r11[ix + 1] < iso) mask |= 64u;
              if (r11[ix] < iso) mask |= 128u;
              const uint8_t nt = kMcTriCount[mask];
              if (nt == 0) {
                continue;
              }
              const int8_t *row = kMcTriTable[mask];
              for (uint8_t k = 0; k < nt; ++k) {
                const int8_t ea = row[k * 3 + 0];
                const int8_t eb = row[k * 3 + 1];
                const int8_t ec = row[k * 3 + 2];
                const size_t ia = (size_t(iz + kMcEdgeOwner[ea][2]) * stride_z +
                                   size_t(iy + kMcEdgeOwner[ea][1]) * stride_y +
                                   size_t(ix + kMcEdgeOwner[ea][0])) * 3u +
                                  size_t(kMcEdgeOwner[ea][3]);
                const size_t ib = (size_t(iz + kMcEdgeOwner[eb][2]) * stride_z +
                                   size_t(iy + kMcEdgeOwner[eb][1]) * stride_y +
                                   size_t(ix + kMcEdgeOwner[eb][0])) * 3u +
                                  size_t(kMcEdgeOwner[eb][3]);
                const size_t ic = (size_t(iz + kMcEdgeOwner[ec][2]) * stride_z +
                                   size_t(iy + kMcEdgeOwner[ec][1]) * stride_y +
                                   size_t(ix + kMcEdgeOwner[ec][0])) * 3u +
                                  size_t(kMcEdgeOwner[ec][3]);
                const size_t to = size_t(tcur) * 3u;
                out_tris[to + 0u] = edge_vid[ia];
                out_tris[to + 1u] = edge_vid[ib];
                out_tris[to + 2u] = edge_vid[ic];
                ++tcur;
              }
            }
          }
        }
      },
      1);

  return 0;
}

ANGELO_GPUSIM_API int32_t angelo_mars_rpn_eval_grid(const AngeloMarsRpnInstr *prog_x,
                                                    int32_t len_x,
                                                    const AngeloMarsRpnInstr *prog_y,
                                                    int32_t len_y,
                                                    const AngeloMarsRpnInstr *prog_z,
                                                    int32_t len_z,
                                                    int32_t nu,
                                                    int32_t nv,
                                                    float u0,
                                                    float u1,
                                                    float v0,
                                                    float v1,
                                                    float *out_xyz,
                                                    int32_t backend)
{
  if (!out_xyz || nu < 1 || nv < 1 ||
      len_x < 0 || len_x > kMaxRpnInstrs ||
      len_y < 0 || len_y > kMaxRpnInstrs ||
      len_z < 0 || len_z > kMaxRpnInstrs ||
      (len_x > 0 && !prog_x) || (len_y > 0 && !prog_y) || (len_z > 0 && !prog_z))
  {
    return -1;
  }
  const int64_t total_pts = int64_t(nu) * int64_t(nv);
  if (total_pts <= 0 || total_pts > kMaxRpnVerts) {
    return -1;
  }

#if defined(__APPLE__) || defined(ANGELO_GPUSIM_HAS_CUDA)
  const bool allow_auto_gpu = (total_pts >= 8192LL);
#endif

#ifdef __APPLE__
  if ((backend == ANGELO_GPUSIM_BACKEND_AUTO && allow_auto_gpu) ||
      backend == ANGELO_GPUSIM_BACKEND_METAL)
  {
    void *mtl_buf = nullptr;
    int64_t mtl_off = 0;
    lookup_metal_heap_buffer(out_xyz, size_t(total_pts) * 3u * sizeof(float), &mtl_buf, &mtl_off);
    const int32_t rc = angelo_mars_metal_rpn_eval_grid(
        prog_x, len_x, prog_y, len_y, prog_z, len_z, nu, nv, u0, u1, v0, v1, out_xyz, mtl_buf, mtl_off);
    if (mtl_buf) {
      angelo_mars_metal_heap_free(mtl_buf);
    }
    if (rc > 0) {
      return rc;
    }
    if (backend == ANGELO_GPUSIM_BACKEND_METAL) {
      return rc;
    }
  }
#endif

#ifdef ANGELO_GPUSIM_HAS_CUDA
  if ((backend == ANGELO_GPUSIM_BACKEND_AUTO && allow_auto_gpu) ||
      backend == ANGELO_GPUSIM_BACKEND_CUDA)
  {
    const int32_t rc = angelo_mars_cuda_rpn_eval_grid(
        prog_x, len_x, prog_y, len_y, prog_z, len_z, nu, nv, u0, u1, v0, v1, out_xyz);
    if (rc > 0) {
      return rc;
    }
    if (backend == ANGELO_GPUSIM_BACKEND_CUDA) {
      return rc;
    }
  }
#endif

  if (backend == ANGELO_GPUSIM_BACKEND_METAL || backend == ANGELO_GPUSIM_BACKEND_CUDA) {
    return -20;
  }

  return rpn_eval_grid_cpu(prog_x, len_x, prog_y, len_y, prog_z, len_z, nu, nv, u0, u1, v0, v1, out_xyz);
}

ANGELO_GPUSIM_API int32_t angelo_mars_mesh_gear(int32_t teeth,
                                                float module_m,
                                                float thickness,
                                                float bore_r,
                                                float pressure_deg,
                                                int32_t max_verts,
                                                int32_t max_tris,
                                                float *out_verts,
                                                int32_t *out_tris,
                                                int32_t *out_nv,
                                                int32_t *out_nt)
{
  if (!out_verts || !out_tris || !out_nv || !out_nt ||
      teeth < 3 || teeth > 512 || module_m <= 1e-6f || thickness <= 1e-6f || bore_r < 0.0f)
  {
    return -1;
  }

  constexpr int32_t kPtsPerTooth = 10;
  const int32_t n_rim = teeth * kPtsPerTooth;
  const bool has_bore = (bore_r > 1e-6f);

  const int32_t need_verts = has_bore ? (4 * n_rim) : (2 * n_rim + 2);
  const int32_t need_tris = has_bore ? (8 * n_rim) : (4 * n_rim);
  *out_nv = need_verts;
  *out_nt = need_tris;
  if (need_verts > max_verts || need_tris > max_tris) {
    return -2;
  }

  const float pdeg = (pressure_deg > 0.0f) ? clampf(pressure_deg, 10.0f, 35.0f) : 20.0f;
  const float alpha = pdeg * (kPi / 180.0f);
  const float r_pitch = 0.5f * module_m * float(teeth);
  const float r_tip = r_pitch + module_m;
  const float r_root = std::max(r_pitch - 1.25f * module_m, 0.2f * r_pitch);
  const float r_base = r_pitch * std::cos(alpha);
  const float r_start = std::max(r_root, r_base);
  const float bore = has_bore ? std::min(bore_r, 0.90f * r_root) : 0.0f;
  const float hz = 0.5f * thickness;

  const float tooth_pitch_ang = (2.0f * kPi) / float(teeth);
  const float hp = 0.5f * tooth_pitch_ang;
  const float half_pitch_ang = 0.5f * hp;
  const float half_base_ang = half_pitch_ang + (std::tan(alpha) - alpha);

  auto flank_half_ang = [&](float r) -> float {
    const float rr = std::max(r, r_base);
    const float ratio = rr / std::max(r_base, 1e-6f);
    const float t = std::sqrt(std::max(0.0f, ratio * ratio - 1.0f));
    const float inv_t = t - std::atan(t);
    return clampf(half_base_ang - inv_t, 0.04f * hp, 0.84f * hp);
  };

  /* Build strictly increasing polar angles & radii around the gear outer contour. */
  std::vector<float> rim_cos(static_cast<size_t>(n_rim));
  std::vector<float> rim_sin(static_cast<size_t>(n_rim));
  std::vector<float> rim_r(static_cast<size_t>(n_rim));

  const float a_start = flank_half_ang(r_start);
  const float a_root = std::min(0.92f * hp, std::max(a_start + 0.06f * hp, 0.68f * hp));

  for (int32_t k = 0; k < teeth; ++k) {
    const float tc = float(k) * tooth_pitch_ang;
    float local_r[kPtsPerTooth];
    float local_a[kPtsPerTooth];

    local_r[0] = r_root;
    local_a[0] = tc - a_root;
    for (int32_t s = 0; s < 4; ++s) {
      const float frac = float(s) / 3.0f;
      const float r = r_start + frac * (r_tip - r_start);
      const float fa = flank_half_ang(r);
      local_r[1 + s] = r;
      local_a[1 + s] = tc - fa;
      local_r[8 - s] = r;
      local_a[8 - s] = tc + fa;
    }
    local_r[9] = r_root;
    local_a[9] = tc + a_root;

    for (int32_t m = 0; m < kPtsPerTooth; ++m) {
      const size_t idx = size_t(k * kPtsPerTooth + m);
      rim_r[idx] = local_r[m];
      rim_cos[idx] = std::cos(local_a[m]);
      rim_sin[idx] = std::sin(local_a[m]);
    }
  }

  /* Emit vertices:
   *  Ring 0 [0..N-1]: top outer (+hz)
   *  Ring 1 [N..2N-1]: bottom outer (-hz)
   *  If bored: Ring 2 [2N..3N-1]: top inner (+hz), Ring 3 [3N..4N-1]: bottom inner (-hz)
   *  If solid: vert 2N: top center (0,0,+hz), vert 2N+1: bottom center (0,0,-hz) */
  for (int32_t i = 0; i < n_rim; ++i) {
    const float x = rim_r[size_t(i)] * rim_cos[size_t(i)];
    const float y = rim_r[size_t(i)] * rim_sin[size_t(i)];
    const size_t v_to = size_t(i) * 3u;
    const size_t v_bo = size_t(n_rim + i) * 3u;
    out_verts[v_to + 0u] = x;
    out_verts[v_to + 1u] = y;
    out_verts[v_to + 2u] = hz;
    out_verts[v_bo + 0u] = x;
    out_verts[v_bo + 1u] = y;
    out_verts[v_bo + 2u] = -hz;
  }

  int32_t tcur = 0;
  auto push_tri = [&](int32_t a, int32_t b, int32_t c) {
    const size_t o = size_t(tcur) * 3u;
    out_tris[o + 0u] = a;
    out_tris[o + 1u] = b;
    out_tris[o + 2u] = c;
    ++tcur;
  };

  if (has_bore) {
    for (int32_t i = 0; i < n_rim; ++i) {
      const float x = bore * rim_cos[size_t(i)];
      const float y = bore * rim_sin[size_t(i)];
      const size_t v_ti = size_t(2 * n_rim + i) * 3u;
      const size_t v_bi = size_t(3 * n_rim + i) * 3u;
      out_verts[v_ti + 0u] = x;
      out_verts[v_ti + 1u] = y;
      out_verts[v_ti + 2u] = hz;
      out_verts[v_bi + 0u] = x;
      out_verts[v_bi + 1u] = y;
      out_verts[v_bi + 2u] = -hz;
    }

    for (int32_t i = 0; i < n_rim; ++i) {
      const int32_t j = (i + 1) % n_rim;
      const int32_t to_i = i;
      const int32_t to_j = j;
      const int32_t bo_i = n_rim + i;
      const int32_t bo_j = n_rim + j;
      const int32_t ti_i = 2 * n_rim + i;
      const int32_t ti_j = 2 * n_rim + j;
      const int32_t bi_i = 3 * n_rim + i;
      const int32_t bi_j = 3 * n_rim + j;

      /* Top annulus (+Z) */
      push_tri(ti_i, to_i, to_j);
      push_tri(ti_i, to_j, ti_j);
      /* Bottom annulus (-Z) */
      push_tri(bo_i, bi_i, bi_j);
      push_tri(bo_i, bi_j, bo_j);
      /* Outer rim (+R) */
      push_tri(bo_i, bo_j, to_j);
      push_tri(bo_i, to_j, to_i);
      /* Inner bore (-R) */
      push_tri(ti_i, ti_j, bi_j);
      push_tri(ti_i, bi_j, bi_i);
    }
  }
  else {
    const int32_t top_c = 2 * n_rim;
    const int32_t bot_c = 2 * n_rim + 1;
    out_verts[size_t(top_c) * 3u + 0u] = 0.0f;
    out_verts[size_t(top_c) * 3u + 1u] = 0.0f;
    out_verts[size_t(top_c) * 3u + 2u] = hz;
    out_verts[size_t(bot_c) * 3u + 0u] = 0.0f;
    out_verts[size_t(bot_c) * 3u + 1u] = 0.0f;
    out_verts[size_t(bot_c) * 3u + 2u] = -hz;

    for (int32_t i = 0; i < n_rim; ++i) {
      const int32_t j = (i + 1) % n_rim;
      const int32_t to_i = i;
      const int32_t to_j = j;
      const int32_t bo_i = n_rim + i;
      const int32_t bo_j = n_rim + j;

      /* Top cap (+Z) */
      push_tri(top_c, to_i, to_j);
      /* Bottom cap (-Z) */
      push_tri(bot_c, bo_j, bo_i);
      /* Outer rim (+R) */
      push_tri(bo_i, bo_j, to_j);
      push_tri(bo_i, to_j, to_i);
    }
  }

  return 0;
}

ANGELO_GPUSIM_API int32_t angelo_mars_mesh_lathe(const float *profile_rz,
                                                 int32_t n_prof,
                                                 int32_t segs,
                                                 int32_t cap_ends,
                                                 int32_t max_verts,
                                                 int32_t max_tris,
                                                 float *out_verts,
                                                 int32_t *out_tris,
                                                 float *out_uvs,
                                                 int32_t *out_nv,
                                                 int32_t *out_nt)
{
  if (!profile_rz || !out_verts || !out_tris || !out_nv || !out_nt ||
      n_prof < 2 || n_prof > 65536 || segs < 3 || segs > 4096)
  {
    return -1;
  }

  constexpr float kPoleEps = 1e-5f;

  struct RZ {
    float r;
    float z;
  };

  /* Clean profile: clamp r >= 0 and drop consecutive duplicate points. */
  std::vector<RZ> pts;
  pts.reserve(size_t(n_prof) + 2u);
  for (int32_t i = 0; i < n_prof; ++i) {
    const float r = std::max(0.0f, profile_rz[i * 2 + 0]);
    const float z = profile_rz[i * 2 + 1];
    if (!std::isfinite(r) || !std::isfinite(z)) {
      return -1;
    }
    if (!pts.empty()) {
      const float dr = r - pts.back().r;
      const float dz = z - pts.back().z;
      if (dr * dr + dz * dz < 1e-12f) {
        continue;
      }
    }
    pts.push_back({r, z});
  }
  if (pts.size() < 2) {
    return -1;
  }

  /* Detect closed profile loop (e.g. torus cross-section) where first == last with r > 0. */
  bool closed_loop = false;
  if (pts.size() >= 4) {
    const float dr = pts.front().r - pts.back().r;
    const float dz = pts.front().z - pts.back().z;
    if (dr * dr + dz * dz < 1e-10f && pts.front().r > kPoleEps) {
      pts.pop_back();
      closed_loop = true;
    }
  }

  /* Ensure interior points (between non-zero rings) don't pinch to r == 0 creating non-manifold poles. */
  if (!closed_loop) {
    if (cap_ends != 0) {
      if (pts.front().r > kPoleEps) {
        pts.insert(pts.begin(), {0.0f, pts.front().z});
      }
      if (pts.back().r > kPoleEps) {
        pts.push_back({0.0f, pts.back().z});
      }
    }
    for (size_t i = 1; i + 1 < pts.size(); ++i) {
      if (pts[i].r <= kPoleEps) {
        pts[i].r = 1e-4f;
      }
    }
  }
  else {
    for (size_t i = 0; i < pts.size(); ++i) {
      if (pts[i].r <= kPoleEps) {
        pts[i].r = 1e-4f;
      }
    }
  }

  /* Enforce outward CCW winding (positive revolved signed volume). */
  double signed_vol = 0.0;
  const size_t np = pts.size();
  const size_t n_seg_prof = closed_loop ? np : (np - 1u);
  for (size_t i = 0; i < n_seg_prof; ++i) {
    const RZ &a = pts[i];
    const RZ &b = pts[(i + 1u) % np];
    signed_vol += (double(a.r) * double(a.r) + double(a.r) * double(b.r) + double(b.r) * double(b.r)) *
                  (double(b.z) - double(a.z));
  }
  if (signed_vol < 0.0) {
    std::reverse(pts.begin(), pts.end());
  }

  /* Compute normalized profile arc-length V coordinate. */
  std::vector<float> prof_v(np, 0.0f);
  float total_arc = 0.0f;
  for (size_t i = 1; i < np; ++i) {
    const float dr = pts[i].r - pts[i - 1].r;
    const float dz = pts[i].z - pts[i - 1].z;
    total_arc += std::sqrt(dr * dr + dz * dz);
    prof_v[i] = total_arc;
  }
  const float inv_arc = (total_arc > 1e-9f) ? (1.0f / total_arc) : 0.0f;
  for (size_t i = 0; i < np; ++i) {
    prof_v[i] *= inv_arc;
  }

  /* Determine per-ring vertex count (1 for collapsed pole, segs for non-zero ring). */
  std::vector<int32_t> ring_start(np, 0);
  std::vector<uint8_t> ring_is_pole(np, 0);
  int32_t total_verts = 0;
  for (size_t i = 0; i < np; ++i) {
    ring_start[i] = total_verts;
    if (!closed_loop && (i == 0 || i + 1 == np) && pts[i].r <= kPoleEps) {
      ring_is_pole[i] = 1;
      total_verts += 1;
    }
    else {
      ring_is_pole[i] = 0;
      total_verts += segs;
    }
  }

  int32_t total_tris = 0;
  for (size_t i = 0; i < n_seg_prof; ++i) {
    const size_t nxt = (i + 1u) % np;
    if (ring_is_pole[i] && ring_is_pole[nxt]) {
      continue;
    }
    if (ring_is_pole[i] || ring_is_pole[nxt]) {
      total_tris += segs;
    }
    else {
      total_tris += 2 * segs;
    }
  }

  *out_nv = total_verts;
  *out_nt = total_tris;
  if (total_verts == 0 || total_tris == 0) {
    return -1;
  }
  if (total_verts > max_verts || total_tris > max_tris) {
    return -2;
  }

  std::vector<float> cos_t(static_cast<size_t>(segs));
  std::vector<float> sin_t(static_cast<size_t>(segs));
  const float dtheta = (2.0f * kPi) / float(segs);
  for (int32_t j = 0; j < segs; ++j) {
    const float th = float(j) * dtheta;
    cos_t[size_t(j)] = std::cos(th);
    sin_t[size_t(j)] = std::sin(th);
  }

  /* Emit vertices and optional UVs. */
  const float inv_segs = 1.0f / float(segs);
  for (size_t i = 0; i < np; ++i) {
    const int32_t base = ring_start[i];
    if (ring_is_pole[i]) {
      const size_t vo = size_t(base) * 3u;
      out_verts[vo + 0u] = 0.0f;
      out_verts[vo + 1u] = 0.0f;
      out_verts[vo + 2u] = pts[i].z;
      if (out_uvs) {
        const size_t uo = size_t(base) * 2u;
        out_uvs[uo + 0u] = 0.5f;
        out_uvs[uo + 1u] = prof_v[i];
      }
    }
    else {
      const float r = pts[i].r;
      const float z = pts[i].z;
      for (int32_t j = 0; j < segs; ++j) {
        const int32_t vid = base + j;
        const size_t vo = size_t(vid) * 3u;
        out_verts[vo + 0u] = r * cos_t[size_t(j)];
        out_verts[vo + 1u] = r * sin_t[size_t(j)];
        out_verts[vo + 2u] = z;
        if (out_uvs) {
          const size_t uo = size_t(vid) * 2u;
          out_uvs[uo + 0u] = float(j) * inv_segs;
          out_uvs[uo + 1u] = prof_v[i];
        }
      }
    }
  }

  /* Emit triangles with consistent outward CCW winding:
   *  - Bottom pole (i is pole, nxt is ring): (pole, r_nxt[j+1], r_nxt[j]) -> normal -Z
   *  - Body quad (i and nxt are rings): (r_i[j], r_i[j+1], r_nxt[j+1]) & (r_i[j], r_nxt[j+1], r_nxt[j]) -> normal +R
   *  - Top pole (i is ring, nxt is pole): (r_i[j], r_i[j+1], pole) -> normal +Z */
  int32_t tcur = 0;
  auto push_tri = [&](int32_t a, int32_t b, int32_t c) {
    const size_t o = size_t(tcur) * 3u;
    out_tris[o + 0u] = a;
    out_tris[o + 1u] = b;
    out_tris[o + 2u] = c;
    ++tcur;
  };

  for (size_t i = 0; i < n_seg_prof; ++i) {
    const size_t nxt = (i + 1u) % np;
    const int32_t b0 = ring_start[i];
    const int32_t b1 = ring_start[nxt];
    if (ring_is_pole[i] && ring_is_pole[nxt]) {
      continue;
    }
    if (ring_is_pole[i]) {
      for (int32_t j = 0; j < segs; ++j) {
        const int32_t j1 = (j + 1) % segs;
        push_tri(b0, b1 + j1, b1 + j);
      }
    }
    else if (ring_is_pole[nxt]) {
      for (int32_t j = 0; j < segs; ++j) {
        const int32_t j1 = (j + 1) % segs;
        push_tri(b0 + j, b0 + j1, b1);
      }
    }
    else {
      for (int32_t j = 0; j < segs; ++j) {
        const int32_t j1 = (j + 1) % segs;
        push_tri(b0 + j, b0 + j1, b1 + j1);
        push_tri(b0 + j, b1 + j1, b1 + j);
      }
    }
  }

  return 0;
}

/* ==================== MARS-05: GPU / UMA HEAP C-ABI ==================== */

ANGELO_GPUSIM_API int64_t angelo_mars_gpu_heap_alloc(int64_t num_bytes, int32_t backend)
{
  if (num_bytes <= 0 || num_bytes > kMaxHeapAllocBytes) {
    return -1;
  }

  MarsHeapEntry entry{};
  entry.size_bytes = num_bytes;
  bool allocated = false;

#ifdef __APPLE__
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_METAL) {
    void *mtl_obj = nullptr;
    void *hptr = nullptr;
    int32_t uma = 0;
    const int32_t rc = angelo_mars_metal_heap_alloc(num_bytes, &mtl_obj, &hptr, &uma);
    if (rc > 0) {
      entry.backend = ANGELO_GPUSIM_BACKEND_METAL;
      entry.unified_memory = uma;
      entry.host_ptr = hptr;
      entry.native_obj = mtl_obj;
      allocated = true;
    }
    else if (backend == ANGELO_GPUSIM_BACKEND_METAL) {
      return int64_t(rc);
    }
  }
#endif

#ifdef ANGELO_GPUSIM_HAS_CUDA
  if (!allocated &&
      (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_CUDA))
  {
    void *cu_obj = nullptr;
    void *hptr = nullptr;
    int32_t uma = 0;
    const int32_t rc = angelo_mars_cuda_heap_alloc(num_bytes, &cu_obj, &hptr, &uma);
    if (rc > 0) {
      entry.backend = ANGELO_GPUSIM_BACKEND_CUDA;
      entry.unified_memory = uma;
      entry.host_ptr = hptr;
      entry.native_obj = cu_obj;
      allocated = true;
    }
    else if (backend == ANGELO_GPUSIM_BACKEND_CUDA) {
      return int64_t(rc);
    }
  }
#endif

  if (!allocated) {
    if (backend == ANGELO_GPUSIM_BACKEND_METAL || backend == ANGELO_GPUSIM_BACKEND_CUDA) {
      return -20;
    }
    void *hptr = aligned_alloc_64(size_t(num_bytes));
    if (!hptr) {
      return -21;
    }
    std::memset(hptr, 0, size_t(num_bytes));
    entry.backend = ANGELO_GPUSIM_BACKEND_CPU;
    entry.unified_memory = 0;
    entry.host_ptr = hptr;
    entry.native_obj = nullptr;
  }

  auto &reg = heap_registry();
  std::lock_guard<std::mutex> lk(reg.mtx);
  const int64_t handle = reg.next_handle++;
  reg.entries.emplace(handle, entry);
  reg.live_bytes += num_bytes;
  return handle;
}

ANGELO_GPUSIM_API int32_t angelo_mars_gpu_heap_upload(int64_t handle,
                                                      const void *src,
                                                      int64_t num_bytes,
                                                      int64_t offset)
{
  if (handle <= 0 || !src || num_bytes < 0 || offset < 0) {
    return -1;
  }
  auto &reg = heap_registry();
  std::lock_guard<std::mutex> lk(reg.mtx);
  auto it = reg.entries.find(handle);
  if (it == reg.entries.end()) {
    return -1;
  }
  const MarsHeapEntry &e = it->second;
  if (offset > e.size_bytes || num_bytes > e.size_bytes - offset) {
    return -2;
  }
  if (num_bytes == 0) {
    return 0;
  }
  if (e.host_ptr) {
    std::memcpy(static_cast<uint8_t *>(e.host_ptr) + offset, src, size_t(num_bytes));
    return 0;
  }
#ifdef ANGELO_GPUSIM_HAS_CUDA
  if (e.backend == ANGELO_GPUSIM_BACKEND_CUDA && e.native_obj) {
    return angelo_mars_cuda_heap_upload(e.native_obj, src, num_bytes, offset);
  }
#endif
  return -23;
}

ANGELO_GPUSIM_API int32_t angelo_mars_gpu_heap_download(int64_t handle,
                                                        void *dst,
                                                        int64_t num_bytes,
                                                        int64_t offset)
{
  if (handle <= 0 || !dst || num_bytes < 0 || offset < 0) {
    return -1;
  }
  auto &reg = heap_registry();
  std::lock_guard<std::mutex> lk(reg.mtx);
  auto it = reg.entries.find(handle);
  if (it == reg.entries.end()) {
    return -1;
  }
  const MarsHeapEntry &e = it->second;
  if (offset > e.size_bytes || num_bytes > e.size_bytes - offset) {
    return -2;
  }
  if (num_bytes == 0) {
    return 0;
  }
  if (e.host_ptr) {
    std::memcpy(dst, static_cast<const uint8_t *>(e.host_ptr) + offset, size_t(num_bytes));
    return 0;
  }
#ifdef ANGELO_GPUSIM_HAS_CUDA
  if (e.backend == ANGELO_GPUSIM_BACKEND_CUDA && e.native_obj) {
    return angelo_mars_cuda_heap_download(e.native_obj, dst, num_bytes, offset);
  }
#endif
  return -23;
}

ANGELO_GPUSIM_API void *angelo_mars_gpu_heap_host_ptr(int64_t handle)
{
  if (handle <= 0) {
    return nullptr;
  }
  auto &reg = heap_registry();
  std::lock_guard<std::mutex> lk(reg.mtx);
  auto it = reg.entries.find(handle);
  if (it == reg.entries.end()) {
    return nullptr;
  }
  return it->second.host_ptr;
}

ANGELO_GPUSIM_API int32_t angelo_mars_gpu_heap_release(int64_t handle)
{
  if (handle <= 0) {
    return -1;
  }
  MarsHeapEntry victim{};
  {
    auto &reg = heap_registry();
    std::lock_guard<std::mutex> lk(reg.mtx);
    auto it = reg.entries.find(handle);
    if (it == reg.entries.end()) {
      return -1;
    }
    victim = it->second;
    reg.live_bytes -= victim.size_bytes;
    reg.entries.erase(it);
  }
  MarsHeapRegistry::free_entry_resources(victim);
  return 0;
}

ANGELO_GPUSIM_API void angelo_mars_gpu_heap_stats(int64_t *out_live_bytes,
                                                  int32_t *out_live_buffers,
                                                  int32_t *out_backend,
                                                  int32_t *out_unified_memory)
{
  int64_t live_b = 0;
  int32_t live_n = 0;
  {
    auto &reg = heap_registry();
    std::lock_guard<std::mutex> lk(reg.mtx);
    live_b = reg.live_bytes;
    live_n = int32_t(reg.entries.size());
  }

  int32_t hw_backend = ANGELO_GPUSIM_BACKEND_CPU;
  int32_t hw_uma = 0;
#ifdef __APPLE__
  if (angelo_mars_metal_available(&hw_uma)) {
    hw_backend = ANGELO_GPUSIM_BACKEND_METAL;
  }
#endif
#ifdef ANGELO_GPUSIM_HAS_CUDA
  if (hw_backend == ANGELO_GPUSIM_BACKEND_CPU && angelo_mars_cuda_available(&hw_uma)) {
    hw_backend = ANGELO_GPUSIM_BACKEND_CUDA;
  }
#endif

  if (out_live_bytes) *out_live_bytes = live_b;
  if (out_live_buffers) *out_live_buffers = live_n;
  if (out_backend) *out_backend = hw_backend;
  if (out_unified_memory) *out_unified_memory = hw_uma;
}

}  // extern "C"
