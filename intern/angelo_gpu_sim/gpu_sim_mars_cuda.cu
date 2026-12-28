/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * NVIDIA CUDA compute kernels (sm_75..90) + persistent CUDA pinned/device GPU heap
 * for Angelo v4.0.0 Mars Forge (MARS-05, MARS-07, MARS-08).
 */

#ifdef ANGELO_GPUSIM_HAS_CUDA

#define ANGELO_MARS_FORGE_INTERNAL
#include "angelo_mars_forge_api.h"

#if !defined(ANGELO_GPUSIM_HIP_BUILD) && !defined(__HIP_PLATFORM_AMD__)
#  include <cuda_runtime.h>
#endif

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <mutex>
#include <new>
#include <vector>

namespace {

__device__ __forceinline__ float cu_mars_clamp(float v, float lo, float hi)
{
  return v < lo ? lo : (v > hi ? hi : v);
}

__device__ __forceinline__ float cu_mars_clamp01(float v)
{
  return v < 0.0f ? 0.0f : (v > 1.0f ? 1.0f : v);
}

__device__ __forceinline__ float cu_mars_eval_prim(const AngeloMarsSdfOp &op,
                                                   float px,
                                                   float py,
                                                   float pz)
{
  const float s = (op.p[7] > 1e-7f) ? op.p[7] : 1.0f;
  const float inv_s = 1.0f / s;
  const float qx = (px - op.p[4]) * inv_s;
  const float qy = (py - op.p[5]) * inv_s;
  const float qz = (pz - op.p[6]) * inv_s;
  float d = 1e6f;

  switch (op.opcode) {
    case 0: {
      const float r = fmaxf(op.p[0], 0.0f);
      d = sqrtf(qx * qx + qy * qy + qz * qz) - r;
      break;
    }
    case 1: {
      const float dx = fabsf(qx) - fmaxf(op.p[0], 0.0f);
      const float dy = fabsf(qy) - fmaxf(op.p[1], 0.0f);
      const float dz = fabsf(qz) - fmaxf(op.p[2], 0.0f);
      const float mx = fmaxf(dx, 0.0f);
      const float my = fmaxf(dy, 0.0f);
      const float mz = fmaxf(dz, 0.0f);
      d = sqrtf(mx * mx + my * my + mz * mz) + fminf(fmaxf(dx, fmaxf(dy, dz)), 0.0f);
      break;
    }
    case 2: {
      const float dr = sqrtf(qx * qx + qy * qy) - fmaxf(op.p[0], 0.0f);
      const float dz = fabsf(qz) - fmaxf(op.p[1], 0.0f);
      const float mr = fmaxf(dr, 0.0f);
      const float mz = fmaxf(dz, 0.0f);
      d = sqrtf(mr * mr + mz * mz) + fminf(fmaxf(dr, dz), 0.0f);
      break;
    }
    case 3: {
      const float R = fmaxf(op.p[0], 0.0f);
      const float r = fmaxf(op.p[1], 0.0f);
      const float qr = sqrtf(qx * qx + qy * qy) - R;
      d = sqrtf(qr * qr + qz * qz) - r;
      break;
    }
    case 4: {
      const float r1 = fmaxf(op.p[0], 0.0f);
      const float r2 = fmaxf(op.p[1], 0.0f);
      const float hh = fmaxf(op.p[2] * 0.5f, 1e-6f);
      const float qx_c = sqrtf(qx * qx + qy * qy);
      const float qy_c = qz;
      const float k1x = r2;
      const float k1y = hh;
      const float k2x = r2 - r1;
      const float k2y = 2.0f * hh;
      const float ca_x = qx_c - fminf(qx_c, (qy_c < 0.0f) ? r1 : r2);
      const float ca_y = fabsf(qy_c) - hh;
      const float k2_dot = fmaxf(k2x * k2x + k2y * k2y, 1e-12f);
      const float t = cu_mars_clamp01(((k1x - qx_c) * k2x + (k1y - qy_c) * k2y) / k2_dot);
      const float cb_x = qx_c - k1x + k2x * t;
      const float cb_y = qy_c - k1y + k2y * t;
      const float sgn = (cb_x < 0.0f && ca_y < 0.0f) ? -1.0f : 1.0f;
      d = sgn * sqrtf(fminf(ca_x * ca_x + ca_y * ca_y, cb_x * cb_x + cb_y * cb_y));
      break;
    }
    case 5: {
      const float r = fmaxf(op.p[0], 0.0f);
      const float hh = fmaxf(op.p[1], 0.0f);
      const float cz = qz - cu_mars_clamp(qz, -hh, hh);
      d = sqrtf(qx * qx + qy * qy + cz * cz) - r;
      break;
    }
    default:
      d = 1e6f;
      break;
  }
  return d * s;
}

__device__ __forceinline__ float cu_mars_eval_bool(int32_t opc, float a, float b, float k)
{
  switch (opc) {
    case 10: return fminf(a, b);
    case 11: return fmaxf(a, -b);
    case 12: return fmaxf(a, b);
    case 13: {
      if (k <= 1e-6f) return fminf(a, b);
      const float h = fmaxf(k - fabsf(a - b), 0.0f) / k;
      return fminf(a, b) - h * h * k * 0.25f;
    }
    case 14: {
      if (k <= 1e-6f) return fmaxf(a, -b);
      const float h = fmaxf(k - fabsf(a + b), 0.0f) / k;
      return fmaxf(a, -b) + h * h * k * 0.25f;
    }
    case 15: {
      if (k <= 1e-6f) return fmaxf(a, b);
      const float h = fmaxf(k - fabsf(a - b), 0.0f) / k;
      return fmaxf(a, b) + h * h * k * 0.25f;
    }
    default:
      return a;
  }
}

__global__ void cu_mars_sdf_eval_grid(const AngeloMarsSdfOp *ops,
                                      int32_t num_ops,
                                      int32_t has_xform,
                                      int32_t nx,
                                      int32_t ny,
                                      int32_t nz,
                                      float bx0,
                                      float by0,
                                      float bz0,
                                      float dx,
                                      float dy,
                                      float dz,
                                      float *out_field)
{
  const int32_t ix = int32_t(blockIdx.x * blockDim.x + threadIdx.x);
  const int32_t iy = int32_t(blockIdx.y * blockDim.y + threadIdx.y);
  const int32_t iz = int32_t(blockIdx.z * blockDim.z + threadIdx.z);
  if (ix >= nx || iy >= ny || iz >= nz) {
    return;
  }

  const float px = bx0 + float(ix) * dx;
  const float py = by0 + float(iy) * dy;
  const float pz = bz0 + float(iz) * dz;
  float result = 1e6f;

  if (has_xform == 0) {
    float vals[64];
    for (int32_t i = 0; i < num_ops; ++i) {
      const AngeloMarsSdfOp op = ops[i];
      if (op.opcode <= 5) {
        vals[i] = cu_mars_eval_prim(op, px, py, pz);
      }
      else if (op.opcode >= 10 && op.opcode <= 15) {
        const float a = (op.arg0 >= 0 && op.arg0 < i) ? vals[op.arg0] : 1e6f;
        const float b = (op.arg1 >= 0 && op.arg1 < i) ? vals[op.arg1] : 1e6f;
        vals[i] = cu_mars_eval_bool(op.opcode, a, b, op.p[0]);
      }
      else {
        vals[i] = 1e6f;
      }
    }
    result = vals[num_ops - 1];
  }
  else {
    int8_t st_node[64];
    uint8_t st_stage[64];
    float st_left[64];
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
      const AngeloMarsSdfOp op = ops[ni];
      const int32_t opc = op.opcode;
      const uint8_t stage = st_stage[top];

      if (opc <= 5) {
        ret_val = cu_mars_eval_prim(op, cur_x, cur_y, cur_z);
        --sp;
      }
      else if (opc >= 10 && opc <= 15) {
        if (stage == 0) {
          st_stage[top] = 1;
          if (sp < 64) {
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
          if (sp < 64) {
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
          ret_val = cu_mars_eval_bool(opc, st_left[top], ret_val, op.p[0]);
          --sp;
        }
      }
      else if (opc == 20 || opc == 21) {
        if (stage == 0) {
          if (tx_sp < 32 && sp < 64) {
            tx_px[tx_sp] = cur_x;
            tx_py[tx_sp] = cur_y;
            tx_pz[tx_sp] = cur_z;
            ++tx_sp;
            if (opc == 20) {
              cur_x -= op.p[0];
              cur_y -= op.p[1];
              cur_z -= op.p[2];
              st_left[top] = 1.0f;
            }
            else {
              const float sx = (fabsf(op.p[0]) > 1e-6f) ? op.p[0] : 1.0f;
              const float sy = (fabsf(op.p[1]) > 1e-6f) ? op.p[1] : ((fabsf(op.p[2]) <= 1e-6f) ? sx : 1.0f);
              const float sz = (fabsf(op.p[2]) > 1e-6f) ? op.p[2] : ((fabsf(op.p[1]) <= 1e-6f) ? sx : 1.0f);
              cur_x /= sx;
              cur_y /= sy;
              cur_z /= sz;
              st_left[top] = fminf(fabsf(sx), fminf(fabsf(sy), fabsf(sz)));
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
    result = ret_val;
  }

  const size_t idx = (size_t(iz) * size_t(ny) + size_t(iy)) * size_t(nx) + size_t(ix);
  out_field[idx] = isfinite(result) ? result : 1e6f;
}

__device__ __forceinline__ float cu_mars_hash2i(int32_t x, int32_t y)
{
  uint32_t h = uint32_t(x) * 374761393u + uint32_t(y) * 668265263u;
  h = (h ^ (h >> 13u)) * 1274126177u;
  h = h ^ (h >> 16u);
  return float(h & 0x00FFFFFFu) * (1.0f / 16777216.0f);
}

__device__ __forceinline__ float cu_mars_value_noise2d(float x, float y)
{
  if (!isfinite(x) || !isfinite(y)) return 0.0f;
  x = cu_mars_clamp(x, -1e6f, 1e6f);
  y = cu_mars_clamp(y, -1e6f, 1e6f);
  const float fx_fl = floorf(x);
  const float fy_fl = floorf(y);
  const int32_t ix = int32_t(fx_fl);
  const int32_t iy = int32_t(fy_fl);
  const float fx = x - fx_fl;
  const float fy = y - fy_fl;
  const float ux = fx * fx * (3.0f - 2.0f * fx);
  const float uy = fy * fy * (3.0f - 2.0f * fy);
  const float n00 = cu_mars_hash2i(ix, iy);
  const float n10 = cu_mars_hash2i(ix + 1, iy);
  const float n01 = cu_mars_hash2i(ix, iy + 1);
  const float n11 = cu_mars_hash2i(ix + 1, iy + 1);
  const float nx0 = n00 + ux * (n10 - n00);
  const float nx1 = n01 + ux * (n11 - n01);
  return nx0 + uy * (nx1 - nx0);
}

__device__ __forceinline__ float cu_mars_fbm2d(float x, float y)
{
  float sum = 0.0f;
  float amp = 0.5f;
  float freq = 1.0f;
  for (int32_t oct = 0; oct < 4; ++oct) {
    sum += amp * cu_mars_value_noise2d(x * freq, y * freq);
    freq *= 2.0f;
    amp *= 0.5f;
  }
  return sum;
}

__device__ __forceinline__ float cu_mars_safe_pow(float a, float b)
{
  if (!isfinite(a) || !isfinite(b)) return 0.0f;
  if (a == 0.0f) return (b == 0.0f) ? 1.0f : 0.0f;
  if (a > 0.0f) {
    const float r = powf(a, b);
    return isfinite(r) ? r : 0.0f;
  }
  const float rb = roundf(b);
  if (fabsf(b - rb) < 1e-5f) {
    const float r = powf(fabsf(a), rb);
    if (!isfinite(r)) return 0.0f;
    const int32_t ib = int32_t(rb);
    return (ib & 1) ? -r : r;
  }
  return 0.0f;
}

__device__ float cu_mars_eval_rpn(const AngeloMarsRpnInstr *prog,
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
    const AngeloMarsRpnInstr ins = prog[k];
    const int32_t op = ins.op;
    if (op <= 6) {
      float val = 0.0f;
      switch (op) {
        case 0: val = ins.imm; break;
        case 1: val = u; break;
        case 2: val = v; break;
        case 3: val = x; break;
        case 4: val = y; break;
        case 5: val = fi; break;
        case 6: val = fj; break;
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
        case 10: r = a + b; break;
        case 11: r = a - b; break;
        case 12: r = a * b; break;
        case 13: r = (fabsf(b) > 1e-12f) ? (a / b) : 0.0f; break;
        case 14: r = cu_mars_safe_pow(a, b); break;
        case 15: r = (fabsf(b) > 1e-12f) ? fmodf(a, b) : 0.0f; break;
        case 16: r = fminf(a, b); break;
        case 17: r = fmaxf(a, b); break;
        default: r = 0.0f; break;
      }
      if (!isfinite(r)) r = 0.0f;
      if (sp < 32) stk[sp++] = r;
      else stk[31] = r;
    }
    else if (op >= 20 && op <= 29) {
      const float a = (sp > 0) ? stk[--sp] : 0.0f;
      float r = 0.0f;
      switch (op) {
        case 20: r = -a; break;
        case 21: r = fabsf(a); break;
        case 22: r = sinf(a); break;
        case 23: r = cosf(a); break;
        case 24: r = tanf(a); break;
        case 25: r = (a > 0.0f) ? sqrtf(a) : 0.0f; break;
        case 26: r = expf(cu_mars_clamp(a, -80.0f, 80.0f)); break;
        case 27: r = (a > 1e-30f) ? logf(a) : 0.0f; break;
        case 28: r = floorf(a); break;
        case 29: r = cu_mars_clamp01(a); break;
        default: r = 0.0f; break;
      }
      if (!isfinite(r)) r = 0.0f;
      if (sp < 32) stk[sp++] = r;
      else stk[31] = r;
    }
    else if (op == 30 || op == 31) {
      const float ny = (sp > 0) ? stk[--sp] : 0.0f;
      const float nx = (sp > 0) ? stk[--sp] : 0.0f;
      float r = (op == 30) ? cu_mars_value_noise2d(nx, ny) : cu_mars_fbm2d(nx, ny);
      if (!isfinite(r)) r = 0.0f;
      if (sp < 32) stk[sp++] = r;
      else stk[31] = r;
    }
  }
  const float out = (sp > 0) ? stk[sp - 1] : fallback_val;
  return isfinite(out) ? out : 0.0f;
}

__global__ void cu_mars_rpn_eval_grid(const AngeloMarsRpnInstr *prog_x,
                                      int32_t len_x,
                                      const AngeloMarsRpnInstr *prog_y,
                                      int32_t len_y,
                                      const AngeloMarsRpnInstr *prog_z,
                                      int32_t len_z,
                                      int32_t nu,
                                      int32_t nv,
                                      float u0,
                                      float du,
                                      float v0,
                                      float dv,
                                      float *out_xyz)
{
  const int32_t iu = int32_t(blockIdx.x * blockDim.x + threadIdx.x);
  const int32_t iv = int32_t(blockIdx.y * blockDim.y + threadIdx.y);
  if (iu >= nu || iv >= nv) {
    return;
  }

  const float fi = float(iu);
  const float fj = float(iv);
  const float u = u0 + fi * du;
  const float v = v0 + fj * dv;

  const float x = (len_x > 0) ? cu_mars_eval_rpn(prog_x, len_x, u, v, u, v, fi, fj, u) : u;
  const float y = (len_y > 0) ? cu_mars_eval_rpn(prog_y, len_y, u, v, x, v, fi, fj, v) : v;
  const float z = (len_z > 0) ? cu_mars_eval_rpn(prog_z, len_z, u, v, x, y, fi, fj, 0.0f) : 0.0f;

  const size_t idx = (size_t(iv) * size_t(nu) + size_t(iu)) * 3u;
  out_xyz[idx + 0u] = x;
  out_xyz[idx + 1u] = y;
  out_xyz[idx + 2u] = z;
}

struct MarsCudaPool {
  struct Entry {
    void *ptr = nullptr;
    size_t cap = 0;
  };
  std::mutex mtx;
  std::vector<Entry> free_list;
  size_t bytes = 0;
  static constexpr size_t kMaxBytes = 256ULL * 1024ULL * 1024ULL;

  void *acquire(size_t req)
  {
    const size_t sz = std::max<size_t>(req, 256u);
    std::lock_guard<std::mutex> lk(mtx);
    size_t best_i = SIZE_MAX;
    size_t best_c = SIZE_MAX;
    for (size_t i = 0; i < free_list.size(); ++i) {
      if (free_list[i].cap >= sz && free_list[i].cap <= sz * 2 && free_list[i].cap < best_c) {
        best_c = free_list[i].cap;
        best_i = i;
      }
    }
    if (best_i != SIZE_MAX) {
      void *p = free_list[best_i].ptr;
      bytes -= free_list[best_i].cap;
      free_list[best_i] = free_list.back();
      free_list.pop_back();
      return p;
    }
    void *p = nullptr;
    if (cudaMalloc(&p, sz) != cudaSuccess) {
      return nullptr;
    }
    return p;
  }

  void release(void *p, size_t req)
  {
    if (!p) {
      return;
    }
    const size_t sz = std::max<size_t>(req, 256u);
    std::lock_guard<std::mutex> lk(mtx);
    if (sz > kMaxBytes / 2) {
      cudaFree(p);
      return;
    }
    while (!free_list.empty() && bytes + sz > kMaxBytes) {
      cudaFree(free_list.front().ptr);
      bytes -= free_list.front().cap;
      free_list.erase(free_list.begin());
    }
    free_list.push_back({p, sz});
    bytes += sz;
  }

  ~MarsCudaPool()
  {
    for (const auto &e : free_list) {
      cudaFree(e.ptr);
    }
    free_list.clear();
  }
};

static MarsCudaPool &mars_cuda_pool()
{
  static MarsCudaPool pool;
  return pool;
}

struct MarsCudaHeapObj {
  void *host_ptr = nullptr;
  void *dev_ptr = nullptr;
  int64_t size_bytes = 0;
  int32_t is_mapped_host = 0;
};

}  // namespace

extern "C" {

int32_t angelo_mars_cuda_available(int32_t *out_unified_memory)
{
  int32_t count = 0;
  if (cudaGetDeviceCount(&count) != cudaSuccess || count <= 0) {
    if (out_unified_memory) {
      *out_unified_memory = 0;
    }
    return 0;
  }
  if (out_unified_memory) {
    int32_t can_map = 0;
    if (cudaDeviceGetAttribute(&can_map, cudaDevAttrCanMapHostMemory, 0) == cudaSuccess) {
      *out_unified_memory = (can_map != 0) ? 1 : 0;
    }
    else {
      *out_unified_memory = 0;
    }
  }
  return 1;
}

int32_t angelo_mars_cuda_sdf_eval_grid(const AngeloMarsSdfOp *ops,
                                       int32_t num_ops,
                                       const float bmin[3],
                                       const float bmax[3],
                                       int32_t nx,
                                       int32_t ny,
                                       int32_t nz,
                                       float *out_field)
{
  if (!angelo_mars_cuda_available(nullptr)) {
    return -20;
  }
  int32_t has_xform = 0;
  for (int32_t i = 0; i < num_ops; ++i) {
    if (ops[i].opcode == ANGELO_MARS_SDF_TRANSLATE || ops[i].opcode == ANGELO_MARS_SDF_SCALE) {
      has_xform = 1;
      break;
    }
  }

  const size_t ops_bytes = size_t(num_ops) * sizeof(AngeloMarsSdfOp);
  const size_t out_bytes = size_t(nx) * size_t(ny) * size_t(nz) * sizeof(float);

  auto *d_ops = static_cast<AngeloMarsSdfOp *>(mars_cuda_pool().acquire(ops_bytes));
  auto *d_out = static_cast<float *>(mars_cuda_pool().acquire(out_bytes));
  if (!d_ops || !d_out) {
    mars_cuda_pool().release(d_ops, ops_bytes);
    mars_cuda_pool().release(d_out, out_bytes);
    return -21;
  }

  bool ok = (cudaMemcpy(d_ops, ops, ops_bytes, cudaMemcpyHostToDevice) == cudaSuccess);
  if (ok) {
    const float dx = (nx > 1) ? ((bmax[0] - bmin[0]) / float(nx - 1)) : 0.0f;
    const float dy = (ny > 1) ? ((bmax[1] - bmin[1]) / float(ny - 1)) : 0.0f;
    const float dz = (nz > 1) ? ((bmax[2] - bmin[2]) / float(nz - 1)) : 0.0f;
    dim3 blk(8, 8, 4);
    dim3 grd(uint32_t((nx + 7) / 8), uint32_t((ny + 7) / 8), uint32_t((nz + 3) / 4));
    cu_mars_sdf_eval_grid<<<grd, blk>>>(
        d_ops, num_ops, has_xform, nx, ny, nz, bmin[0], bmin[1], bmin[2], dx, dy, dz, d_out);
    ok = (cudaGetLastError() == cudaSuccess && cudaDeviceSynchronize() == cudaSuccess &&
          cudaMemcpy(out_field, d_out, out_bytes, cudaMemcpyDeviceToHost) == cudaSuccess);
  }

  mars_cuda_pool().release(d_ops, ops_bytes);
  mars_cuda_pool().release(d_out, out_bytes);
  return ok ? ANGELO_GPUSIM_BACKEND_CUDA : -23;
}

int32_t angelo_mars_cuda_rpn_eval_grid(const AngeloMarsRpnInstr *prog_x,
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
  if (!angelo_mars_cuda_available(nullptr)) {
    return -20;
  }

  const size_t bx = size_t(std::max<int32_t>(1, len_x)) * sizeof(AngeloMarsRpnInstr);
  const size_t by = size_t(std::max<int32_t>(1, len_y)) * sizeof(AngeloMarsRpnInstr);
  const size_t bz = size_t(std::max<int32_t>(1, len_z)) * sizeof(AngeloMarsRpnInstr);
  const size_t out_bytes = size_t(nu) * size_t(nv) * 3u * sizeof(float);

  AngeloMarsRpnInstr *d_px = (len_x > 0) ? static_cast<AngeloMarsRpnInstr *>(mars_cuda_pool().acquire(bx)) : nullptr;
  AngeloMarsRpnInstr *d_py = (len_y > 0) ? static_cast<AngeloMarsRpnInstr *>(mars_cuda_pool().acquire(by)) : nullptr;
  AngeloMarsRpnInstr *d_pz = (len_z > 0) ? static_cast<AngeloMarsRpnInstr *>(mars_cuda_pool().acquire(bz)) : nullptr;
  auto *d_out = static_cast<float *>(mars_cuda_pool().acquire(out_bytes));
  if ((len_x > 0 && !d_px) || (len_y > 0 && !d_py) || (len_z > 0 && !d_pz) || !d_out) {
    mars_cuda_pool().release(d_px, bx);
    mars_cuda_pool().release(d_py, by);
    mars_cuda_pool().release(d_pz, bz);
    mars_cuda_pool().release(d_out, out_bytes);
    return -21;
  }

  bool ok = true;
  if (len_x > 0) ok = ok && (cudaMemcpy(d_px, prog_x, size_t(len_x) * sizeof(AngeloMarsRpnInstr), cudaMemcpyHostToDevice) == cudaSuccess);
  if (len_y > 0) ok = ok && (cudaMemcpy(d_py, prog_y, size_t(len_y) * sizeof(AngeloMarsRpnInstr), cudaMemcpyHostToDevice) == cudaSuccess);
  if (len_z > 0) ok = ok && (cudaMemcpy(d_pz, prog_z, size_t(len_z) * sizeof(AngeloMarsRpnInstr), cudaMemcpyHostToDevice) == cudaSuccess);
  if (ok) {
    const float du = (nu > 1) ? ((u1 - u0) / float(nu - 1)) : 0.0f;
    const float dv = (nv > 1) ? ((v1 - v0) / float(nv - 1)) : 0.0f;
    dim3 blk(16, 16, 1);
    dim3 grd(uint32_t((nu + 15) / 16), uint32_t((nv + 15) / 16), 1);
    cu_mars_rpn_eval_grid<<<grd, blk>>>(
        d_px, len_x, d_py, len_y, d_pz, len_z, nu, nv, u0, du, v0, dv, d_out);
    ok = (cudaGetLastError() == cudaSuccess && cudaDeviceSynchronize() == cudaSuccess &&
          cudaMemcpy(out_xyz, d_out, out_bytes, cudaMemcpyDeviceToHost) == cudaSuccess);
  }

  mars_cuda_pool().release(d_px, bx);
  mars_cuda_pool().release(d_py, by);
  mars_cuda_pool().release(d_pz, bz);
  mars_cuda_pool().release(d_out, out_bytes);
  return ok ? ANGELO_GPUSIM_BACKEND_CUDA : -23;
}

int32_t angelo_mars_cuda_heap_alloc(int64_t num_bytes,
                                    void **out_handle_obj,
                                    void **out_host_ptr,
                                    int32_t *out_unified_memory)
{
  if (num_bytes <= 0 || !out_handle_obj || !out_host_ptr) {
    return -1;
  }
  if (!angelo_mars_cuda_available(nullptr)) {
    return -20;
  }

  auto *obj = new (std::nothrow) MarsCudaHeapObj();
  if (!obj) {
    return -21;
  }
  obj->size_bytes = num_bytes;
  const size_t alloc_len = std::max<size_t>((size_t(num_bytes) + 63ULL) & ~63ULL, 64u);

  /* Prefer pinned mapped host memory (zero-copy PCIe/NVLink UMA pointer). */
  void *hptr = nullptr;
  void *dptr = nullptr;
  if (cudaHostAlloc(&hptr, alloc_len, cudaHostAllocMapped) == cudaSuccess) {
    if (cudaHostGetDevicePointer(&dptr, hptr, 0) == cudaSuccess) {
      std::memset(hptr, 0, size_t(num_bytes));
      obj->host_ptr = hptr;
      obj->dev_ptr = dptr;
      obj->is_mapped_host = 1;
      *out_handle_obj = obj;
      *out_host_ptr = hptr;
      if (out_unified_memory) {
        *out_unified_memory = 1;
      }
      return ANGELO_GPUSIM_BACKEND_CUDA;
    }
    cudaFreeHost(hptr);
  }

  /* Fallback to discrete device-only VRAM buffer. */
  if (cudaMalloc(&dptr, alloc_len) != cudaSuccess) {
    delete obj;
    return -21;
  }
  cudaMemset(dptr, 0, alloc_len);
  obj->host_ptr = nullptr;
  obj->dev_ptr = dptr;
  obj->is_mapped_host = 0;
  *out_handle_obj = obj;
  *out_host_ptr = nullptr;
  if (out_unified_memory) {
    *out_unified_memory = 0;
  }
  return ANGELO_GPUSIM_BACKEND_CUDA;
}

int32_t angelo_mars_cuda_heap_upload(void *handle_obj,
                                     const void *src,
                                     int64_t num_bytes,
                                     int64_t offset)
{
  auto *obj = static_cast<MarsCudaHeapObj *>(handle_obj);
  if (!obj || !src || num_bytes < 0 || offset < 0 || offset + num_bytes > obj->size_bytes) {
    return -1;
  }
  if (num_bytes == 0) {
    return 0;
  }
  if (obj->host_ptr) {
    std::memcpy(static_cast<uint8_t *>(obj->host_ptr) + offset, src, size_t(num_bytes));
    return 0;
  }
  void *dst = static_cast<uint8_t *>(obj->dev_ptr) + offset;
  return (cudaMemcpy(dst, src, size_t(num_bytes), cudaMemcpyHostToDevice) == cudaSuccess) ? 0 : -23;
}

int32_t angelo_mars_cuda_heap_download(void *handle_obj,
                                       void *dst,
                                       int64_t num_bytes,
                                       int64_t offset)
{
  auto *obj = static_cast<MarsCudaHeapObj *>(handle_obj);
  if (!obj || !dst || num_bytes < 0 || offset < 0 || offset + num_bytes > obj->size_bytes) {
    return -1;
  }
  if (num_bytes == 0) {
    return 0;
  }
  if (obj->host_ptr) {
    std::memcpy(dst, static_cast<const uint8_t *>(obj->host_ptr) + offset, size_t(num_bytes));
    return 0;
  }
  const void *src = static_cast<const uint8_t *>(obj->dev_ptr) + offset;
  return (cudaMemcpy(dst, src, size_t(num_bytes), cudaMemcpyDeviceToHost) == cudaSuccess) ? 0 : -23;
}

void angelo_mars_cuda_heap_free(void *handle_obj)
{
  auto *obj = static_cast<MarsCudaHeapObj *>(handle_obj);
  if (!obj) {
    return;
  }
  if (obj->is_mapped_host && obj->host_ptr) {
    cudaFreeHost(obj->host_ptr);
  }
  else if (obj->dev_ptr) {
    cudaFree(obj->dev_ptr);
  }
  delete obj;
}

}  // extern "C"

#endif /* ANGELO_GPUSIM_HAS_CUDA */
