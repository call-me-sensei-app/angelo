/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * Angelo v4.1.0 Cross-Platform Native Two-Way Coupled Airflow Solver.
 *
 * Implements:
 *  - Multi-threaded C++17 reference Eulerian airflow engine (RK2/BFECC velocity advection,
 *    Fedkiw vorticity confinement, solid-wall & thin-sheet permeability pressure projection,
 *    RBGS/SOR-preconditioned pressure solve with normalized residual tracking).
 *  - Conservative two-way cloth (triangle quadrature) and hair (slender-rod segment with
 *    density sheltering) momentum exchange: exact equal-and-opposite impulse accounting
 *    between Eulerian air cells and structural vertices/nodes.
 *  - Closed-mesh, cone, disk, and slot nozzle emitters with WORLD/LOCAL velocity space,
 *    transform rotation, emitter motion inheritance, and deterministic overlap normalization.
 *  - Atomic snapshot/restore for coupled IPC trial rollbacks.
 *  - Native bidirectional RK2 streamline tracing and solid-sliding tracer advection.
 *  - Seamless GPU dispatch to Apple Metal, NVIDIA CUDA, and AMD HIP via AngeloAirflowBackendVTable.
 */

#include "angelo_airflow_api.h"
#include "gpu_sim_airflow_internal.h"
#include "gpu_sim_internal.h"
#include "gpu_sim_parallel.hh"

#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <cstring>
#include <limits>
#include <unordered_map>
#include <unordered_set>
#include <vector>

namespace {

static constexpr int32_t kMaxAxis = 160;
static constexpr int32_t kMaxTotalCells = 2097152; /* 128^3 */
static constexpr int32_t kMaxNozzleMeshes = 16;

inline int32_t clampi(int32_t v, int32_t lo, int32_t hi)
{
  return v < lo ? lo : (v > hi ? hi : v);
}

inline float clampf(float v, float lo, float hi)
{
  if (!std::isfinite(v)) return lo;
  return v < lo ? lo : (v > hi ? hi : v);
}

inline int32_t floor_clampi(float v, int32_t lo, int32_t hi)
{
  if (!std::isfinite(v)) return lo;
  const float f = std::floor(v);
  if (f <= float(lo)) return lo;
  if (f >= float(hi)) return hi;
  return int32_t(f);
}

inline int32_t ceil_clampi(float v, int32_t lo, int32_t hi)
{
  if (!std::isfinite(v)) return lo;
  const float c = std::ceil(v);
  if (c <= float(lo)) return lo;
  if (c >= float(hi)) return hi;
  return int32_t(c);
}

inline int64_t quantize_coord_i64(float v)
{
  if (!std::isfinite(v)) return 0;
  const double d = std::max(-1e12, std::min(1e12, double(v) * 1e5));
  return int64_t(std::llround(d));
}

inline bool all_finite_buf(const float *buf, size_t n)
{
  if (!buf) return true;
  for (size_t i = 0; i < n; ++i) {
    if (!std::isfinite(buf[i])) return false;
  }
  return true;
}

inline bool is_finite3(const float a[3])
{
  return std::isfinite(a[0]) && std::isfinite(a[1]) && std::isfinite(a[2]);
}

inline float dot3(const float a[3], const float b[3])
{
  return a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
}

inline void cross3(const float a[3], const float b[3], float out[3])
{
  out[0] = a[1] * b[2] - a[2] * b[1];
  out[1] = a[2] * b[0] - a[0] * b[2];
  out[2] = a[0] * b[1] - a[1] * b[0];
}

inline float len3(const float a[3])
{
  return std::sqrt(dot3(a, a));
}

/* Closest point distance squared from point P to triangle (A, B, C). */
static float point_tri_dist_sq(const float p[3],
                               const float a[3],
                               const float b[3],
                               const float c[3])
{
  const float ab[3] = {b[0] - a[0], b[1] - a[1], b[2] - a[2]};
  const float ac[3] = {c[0] - a[0], c[1] - a[1], c[2] - a[2]};
  const float ap[3] = {p[0] - a[0], p[1] - a[1], p[2] - a[2]};
  const float d1 = dot3(ab, ap);
  const float d2 = dot3(ac, ap);
  if (d1 <= 0.0f && d2 <= 0.0f) return dot3(ap, ap);

  const float bp[3] = {p[0] - b[0], p[1] - b[1], p[2] - b[2]};
  const float d3 = dot3(ab, bp);
  const float d4 = dot3(ac, bp);
  if (d3 >= 0.0f && d4 <= d3) return dot3(bp, bp);

  const float vc = d1 * d4 - d3 * d2;
  if (vc <= 0.0f && d1 >= 0.0f && d3 <= 0.0f) {
    const float v = d1 / std::max(1e-20f, d1 - d3);
    const float q[3] = {a[0] + v * ab[0] - p[0], a[1] + v * ab[1] - p[1], a[2] + v * ab[2] - p[2]};
    return dot3(q, q);
  }

  const float cp[3] = {p[0] - c[0], p[1] - c[1], p[2] - c[2]};
  const float d5 = dot3(ab, cp);
  const float d6 = dot3(ac, cp);
  if (d6 >= 0.0f && d5 <= d6) return dot3(cp, cp);

  const float vb = d5 * d2 - d1 * d6;
  if (vb <= 0.0f && d2 >= 0.0f && d6 <= 0.0f) {
    const float w = d2 / std::max(1e-20f, d2 - d6);
    const float q[3] = {a[0] + w * ac[0] - p[0], a[1] + w * ac[1] - p[1], a[2] + w * ac[2] - p[2]};
    return dot3(q, q);
  }

  const float va = d3 * d6 - d5 * d4;
  if (va <= 0.0f && (d4 - d3) >= 0.0f && (d5 - d6) >= 0.0f) {
    const float w = (d4 - d3) / std::max(1e-20f, (d4 - d3) + (d5 - d6));
    const float bc[3] = {c[0] - b[0], c[1] - b[1], c[2] - b[2]};
    const float q[3] = {b[0] + w * bc[0] - p[0], b[1] + w * bc[1] - p[1], b[2] + w * bc[2] - p[2]};
    return dot3(q, q);
  }

  const float denom = 1.0f / std::max(1e-20f, va + vb + vc);
  const float v = vb * denom;
  const float w = vc * denom;
  const float q[3] = {
      a[0] + ab[0] * v + ac[0] * w - p[0],
      a[1] + ab[1] * v + ac[1] * w - p[1],
      a[2] + ab[2] * v + ac[2] * w - p[2],
  };
  return dot3(q, q);
}

/* Ray (+X direction) vs triangle intersection for closed-mesh inside/outside parity test. */
static bool ray_pos_x_hits_tri(const float p[3],
                               const float a[3],
                               const float b[3],
                               const float c[3])
{
  /* Perturb query Y/Z slightly by deterministic irrational epsilon to avoid edge/vertex degeneracies. */
  const float py = p[1] + 1.37e-6f;
  const float pz = p[2] + 2.71e-6f;
  const float e1y = b[1] - a[1], e1z = b[2] - a[2];
  const float e2y = c[1] - a[1], e2z = c[2] - a[2];
  const float det = e1y * e2z - e1z * e2y;
  if (std::fabs(det) < 1e-18f) return false;
  const float inv = 1.0f / det;
  const float ty = py - a[1], tz = pz - a[2];
  const float u = (ty * e2z - tz * e2y) * inv;
  if (u < 0.0f || u > 1.0f) return false;
  const float v = (e1y * tz - e1z * ty) * inv;
  if (v < 0.0f || u + v > 1.0f) return false;
  const float x_hit = a[0] + u * (b[0] - a[0]) + v * (c[0] - a[0]);
  return x_hit > p[0];
}

static bool point_inside_closed_mesh(const float p[3],
                                     const float *tris,
                                     int32_t num_tris,
                                     const float bb_min[3],
                                     const float bb_max[3])
{
  if (num_tris < 4) return false;
  if (p[0] < bb_min[0] || p[0] > bb_max[0] ||
      p[1] < bb_min[1] || p[1] > bb_max[1] ||
      p[2] < bb_min[2] || p[2] > bb_max[2])
  {
    return false;
  }
  int32_t hits = 0;
  for (int32_t t = 0; t < num_tris; ++t) {
    const float *a = tris + size_t(t) * 9;
    const float *b = a + 3;
    const float *c = a + 6;
    const float min_y = std::min(a[1], std::min(b[1], c[1]));
    const float max_y = std::max(a[1], std::max(b[1], c[1]));
    if (p[1] < min_y - 1e-5f || p[1] > max_y + 1e-5f) continue;
    const float min_z = std::min(a[2], std::min(b[2], c[2]));
    const float max_z = std::max(a[2], std::max(b[2], c[2]));
    if (p[2] < min_z - 1e-5f || p[2] > max_z + 1e-5f) continue;
    if (ray_pos_x_hits_tri(p, a, b, c)) hits++;
  }
  return (hits & 1) != 0;
}

static float sample_trilinear(const float *f, int32_t nx, int32_t ny, int32_t nz,
                              float gx, float gy, float gz)
{
  gx = clampf(gx, 0.0f, float(nx - 1) - 1e-4f);
  gy = clampf(gy, 0.0f, float(ny - 1) - 1e-4f);
  gz = clampf(gz, 0.0f, float(nz - 1) - 1e-4f);
  const int32_t i0 = int32_t(gx), j0 = int32_t(gy), k0 = int32_t(gz);
  const int32_t i1 = std::min(i0 + 1, nx - 1);
  const int32_t j1 = std::min(j0 + 1, ny - 1);
  const int32_t k1 = std::min(k0 + 1, nz - 1);
  const float tx = gx - float(i0), ty = gy - float(j0), tz = gz - float(k0);
  const size_t sy = size_t(nx), sz = size_t(nx) * size_t(ny);
  const float c000 = f[size_t(k0) * sz + size_t(j0) * sy + size_t(i0)];
  const float c100 = f[size_t(k0) * sz + size_t(j0) * sy + size_t(i1)];
  const float c010 = f[size_t(k0) * sz + size_t(j1) * sy + size_t(i0)];
  const float c110 = f[size_t(k0) * sz + size_t(j1) * sy + size_t(i1)];
  const float c001 = f[size_t(k1) * sz + size_t(j0) * sy + size_t(i0)];
  const float c101 = f[size_t(k1) * sz + size_t(j0) * sy + size_t(i1)];
  const float c011 = f[size_t(k1) * sz + size_t(j1) * sy + size_t(i0)];
  const float c111 = f[size_t(k1) * sz + size_t(j1) * sy + size_t(i1)];
  const float c00 = c000 + (c100 - c000) * tx;
  const float c10 = c010 + (c110 - c010) * tx;
  const float c01 = c001 + (c101 - c001) * tx;
  const float c11 = c011 + (c111 - c011) * tx;
  const float c0 = c00 + (c10 - c00) * ty;
  const float c1 = c01 + (c11 - c01) * ty;
  return c0 + (c1 - c0) * tz;
}

static void sample_minmax(const float *f, int32_t nx, int32_t ny, int32_t nz,
                          float gx, float gy, float gz, float &out_lo, float &out_hi)
{
  gx = clampf(gx, 0.0f, float(nx - 1) - 1e-4f);
  gy = clampf(gy, 0.0f, float(ny - 1) - 1e-4f);
  gz = clampf(gz, 0.0f, float(nz - 1) - 1e-4f);
  const int32_t i0 = int32_t(gx), j0 = int32_t(gy), k0 = int32_t(gz);
  const int32_t i1 = std::min(i0 + 1, nx - 1);
  const int32_t j1 = std::min(j0 + 1, ny - 1);
  const int32_t k1 = std::min(k0 + 1, nz - 1);
  const size_t sy = size_t(nx), sz = size_t(nx) * size_t(ny);
  float lo = std::numeric_limits<float>::max();
  float hi = -std::numeric_limits<float>::max();
  const int32_t ks[2] = {k0, k1}, js[2] = {j0, j1}, is[2] = {i0, i1};
  for (int ck = 0; ck < 2; ++ck) {
    for (int cj = 0; cj < 2; ++cj) {
      for (int ci = 0; ci < 2; ++ci) {
        const float v = f[size_t(ks[ck]) * sz + size_t(js[cj]) * sy + size_t(is[ci])];
        if (v < lo) lo = v;
        if (v > hi) hi = v;
      }
    }
  }
  out_lo = lo;
  out_hi = hi;
}

/* Invert affine 3x4 row-major matrix (returns false if singular). */
static bool invert_affine_3x4(const float m[12], float inv[12], float &out_det)
{
  const float a00 = m[0], a01 = m[1], a02 = m[2], tx = m[3];
  const float a10 = m[4], a11 = m[5], a12 = m[6], ty = m[7];
  const float a20 = m[8], a21 = m[9], a22 = m[10], tz = m[11];
  const float c00 = a11 * a22 - a12 * a21;
  const float c01 = -(a10 * a22 - a12 * a20);
  const float c02 = a10 * a21 - a11 * a20;
  const float det = a00 * c00 + a01 * c01 + a02 * c02;
  out_det = det;
  if (!std::isfinite(det) || std::fabs(det) < 1e-12f) return false;
  const float id = 1.0f / det;
  inv[0] = c00 * id;
  inv[1] = -(a01 * a22 - a02 * a21) * id;
  inv[2] = (a01 * a12 - a02 * a11) * id;
  inv[4] = c01 * id;
  inv[5] = (a00 * a22 - a02 * a20) * id;
  inv[6] = -(a00 * a12 - a02 * a10) * id;
  inv[8] = c02 * id;
  inv[9] = -(a00 * a21 - a01 * a20) * id;
  inv[10] = (a00 * a11 - a01 * a10) * id;
  inv[3] = -(inv[0] * tx + inv[1] * ty + inv[2] * tz);
  inv[7] = -(inv[4] * tx + inv[5] * ty + inv[6] * tz);
  inv[11] = -(inv[8] * tx + inv[9] * ty + inv[10] * tz);
  return true;
}

/* Extract pure orthonormal rotation via modified Gram-Schmidt (eliminates scale & shear). */
static void rotation_transform_vec(const float m[12], const float v[3], float out[3])
{
  float e0[3] = {m[0], m[4], m[8]};
  float e1[3] = {m[1], m[5], m[9]};
  float e2[3] = {m[2], m[6], m[10]};
  float l0 = len3(e0);
  if (l0 > 1e-12f) {
    e0[0] /= l0; e0[1] /= l0; e0[2] /= l0;
  }
  else {
    e0[0] = 1.0f; e0[1] = 0.0f; e0[2] = 0.0f;
  }
  const float d01 = dot3(e0, e1);
  e1[0] -= d01 * e0[0]; e1[1] -= d01 * e0[1]; e1[2] -= d01 * e0[2];
  float l1 = len3(e1);
  if (l1 > 1e-12f) {
    e1[0] /= l1; e1[1] /= l1; e1[2] /= l1;
  }
  else {
    float tmp[3] = {std::fabs(e0[0]) < 0.9f ? 1.0f : 0.0f, std::fabs(e0[0]) < 0.9f ? 0.0f : 1.0f, 0.0f};
    cross3(e0, tmp, e1);
    l1 = std::max(1e-12f, len3(e1));
    e1[0] /= l1; e1[1] /= l1; e1[2] /= l1;
  }
  /* Preserve handedness of the original 3x3 while ensuring exact orthogonality to (e0, e1). */
  float c01[3];
  cross3(e0, e1, c01);
  const float sgn = (dot3(c01, e2) < 0.0f) ? -1.0f : 1.0f;
  e2[0] = sgn * c01[0]; e2[1] = sgn * c01[1]; e2[2] = sgn * c01[2];
  for (int k = 0; k < 3; ++k) {
    out[k] = e0[k] * v[0] + e1[k] * v[1] + e2[k] * v[2];
  }
}

struct NozzleMeshSlot {
  std::vector<float> tris; /* local space [num_tris * 9] */
  int32_t num_tris = 0;
  float bb_min[3] = {0, 0, 0};
  float bb_max[3] = {0, 0, 0};
};

}  // namespace

struct AngeloAirflowSim {
  AngeloAirflowDesc desc{};
  int32_t backend_used = ANGELO_GPUSIM_BACKEND_CPU;
  const AngeloAirflowBackendVTable *gpu_vt = nullptr;
  AngeloAirflowGpuContext *gpu_ctx = nullptr;

  size_t n3 = 0;
  std::vector<float> u, v, w;
  std::vector<float> u_tmp, v_tmp, w_tmp;
  std::vector<float> fwd, bwd;
  std::vector<float> div, p, p_tmp;
  std::vector<float> wx, wy, wz, omag;
  std::vector<uint8_t> solid;
  std::vector<float> solid_u, solid_v, solid_w;
  /* Directional per-MAC-face openness [0 = impermeable wall/cloth, 1 = open air] and sheet velocity. */
  std::vector<float> face_open_x, face_open_y, face_open_z;
  std::vector<float> face_vel_x, face_vel_y, face_vel_z;
  /* Per-substep nozzle forcing fields (applied inside every fluid substep on CPU & GPU). */
  std::vector<float> noz_w, noz_u, noz_v, noz_wz;
  std::vector<float> strand_occ;

  /* Persistent double-precision sub-ULP reaction residual buffers carried across float32 grid commits. */
  std::vector<double> rx_rem_u, rx_rem_v, rx_rem_w;

  /* Atomic trial snapshot buffers. */
  bool has_snapshot = false;
  std::vector<float> snap_u, snap_v, snap_w, snap_p;
  std::vector<uint8_t> snap_solid;
  std::vector<float> snap_solid_u, snap_solid_v, snap_solid_w;
  std::vector<float> snap_fox, snap_foy, snap_foz;
  std::vector<float> snap_fvx, snap_fvy, snap_fvz;
  std::vector<double> snap_rx_rem_u, snap_rx_rem_v, snap_rx_rem_w;

  NozzleMeshSlot nozzle_meshes[kMaxNozzleMeshes];
};

namespace {

static const AngeloAirflowBackendVTable *resolve_airflow_gpu_vtable(int32_t requested,
                                                                      int32_t &out_backend)
{
  auto try_metal = [&]() -> const AngeloAirflowBackendVTable * {
#ifdef __APPLE__
    const AngeloAirflowBackendVTable *vt = angelo_gpu_sim_metal_airflow_vtable();
    if (vt && vt->airflow_create && vt->airflow_step_fluid) return vt;
#endif
    return nullptr;
  };
  auto try_cuda = [&]() -> const AngeloAirflowBackendVTable * {
#ifdef ANGELO_GPUSIM_HAS_CUDA
    const AngeloAirflowBackendVTable *vt = angelo_gpu_sim_cuda_airflow_vtable();
    if (vt && vt->airflow_create && vt->airflow_step_fluid) return vt;
#endif
    return nullptr;
  };
  auto try_hip = [&]() -> const AngeloAirflowBackendVTable * {
    const AngeloAirflowBackendVTable *vt = angelo_gpu_sim_hip_airflow_vtable();
    if (vt && vt->airflow_create && vt->airflow_step_fluid) return vt;
    return nullptr;
  };

  auto try_oneapi = [&]() -> const AngeloAirflowBackendVTable * {
    const AngeloAirflowBackendVTable *vt = angelo_gpu_sim_oneapi_airflow_vtable();
    if (vt && vt->airflow_create && vt->airflow_step_fluid) return vt;
    return nullptr;
  };

  if (requested == ANGELO_GPUSIM_BACKEND_CPU) {
    out_backend = ANGELO_GPUSIM_BACKEND_CPU;
    return nullptr;
  }
  if (requested == ANGELO_GPUSIM_BACKEND_METAL) {
    const auto *vt = try_metal();
    out_backend = vt ? ANGELO_GPUSIM_BACKEND_METAL : -1;
    return vt;
  }
  if (requested == ANGELO_GPUSIM_BACKEND_CUDA) {
    const auto *vt = try_cuda();
    out_backend = vt ? ANGELO_GPUSIM_BACKEND_CUDA : -1;
    return vt;
  }
  if (requested == ANGELO_GPUSIM_BACKEND_HIP) {
    const auto *vt = try_hip();
    out_backend = vt ? ANGELO_GPUSIM_BACKEND_HIP : -1;
    return vt;
  }
  if (requested == ANGELO_GPUSIM_BACKEND_ONEAPI) {
    const auto *vt = try_oneapi();
    out_backend = vt ? ANGELO_GPUSIM_BACKEND_ONEAPI : -1;
    return vt;
  }
  /* AUTO: prefer Metal -> CUDA -> HIP -> OneAPI -> parallel C++17 CPU. */
  if (const auto *vt = try_metal()) {
    out_backend = ANGELO_GPUSIM_BACKEND_METAL;
    return vt;
  }
  if (const auto *vt = try_cuda()) {
    out_backend = ANGELO_GPUSIM_BACKEND_CUDA;
    return vt;
  }
  if (const auto *vt = try_hip()) {
    out_backend = ANGELO_GPUSIM_BACKEND_HIP;
    return vt;
  }
  if (const auto *vt = try_oneapi()) {
    out_backend = ANGELO_GPUSIM_BACKEND_ONEAPI;
    return vt;
  }
  out_backend = ANGELO_GPUSIM_BACKEND_CPU;
  return nullptr;
}

static inline bool cpu_face_solid(const std::vector<uint8_t> &solid,
                                  int32_t nx, int32_t ny,
                                  int32_t i, int32_t j, int32_t k, int32_t axis)
{
  const size_t sy = size_t(nx), sz = size_t(nx) * size_t(ny);
  const size_t idx = size_t(k) * sz + size_t(j) * sy + size_t(i);
  if (solid[idx]) return true;
  if (axis == 0 && i > 0 && solid[idx - 1]) return true;
  if (axis == 1 && j > 0 && solid[idx - sy]) return true;
  if (axis == 2 && k > 0 && solid[idx - sz]) return true;
  return false;
}

static inline void sample_mac_vel_cpu(const float *u, const float *v, const float *w,
                                      int32_t nx, int32_t ny, int32_t nz,
                                      float fx, float fy, float fz,
                                      float out_v[3])
{
  out_v[0] = sample_trilinear(u, nx, ny, nz, fx, fy - 0.5f, fz - 0.5f);
  out_v[1] = sample_trilinear(v, nx, ny, nz, fx - 0.5f, fy, fz - 0.5f);
  out_v[2] = sample_trilinear(w, nx, ny, nz, fx - 0.5f, fy - 0.5f, fz);
}

static void cpu_advect_component(AngeloAirflowSim &S,
                                 const std::vector<float> &src,
                                 std::vector<float> &dst,
                                 const std::vector<float> &u,
                                 const std::vector<float> &v,
                                 const std::vector<float> &w,
                                 float dt,
                                 bool use_bfecc,
                                 float ambient_val,
                                 int32_t axis)
{
  const int32_t nx = S.desc.nx, ny = S.desc.ny, nz = S.desc.nz;
  const size_t sy = size_t(nx), sz = size_t(nx) * size_t(ny);
  const float inv_dx = 1.0f / S.desc.dx;
  const float ox = (axis == 0) ? 0.0f : 0.5f;
  const float oy = (axis == 1) ? 0.0f : 0.5f;
  const float oz = (axis == 2) ? 0.0f : 0.5f;

  /* Exact staggered-MAC RK2 midpoint back-trace -> S.fwd. */
  angelo_gpu_sim::parallel_for(nz, [&](int32_t k0, int32_t k1) {
    for (int32_t k = k0; k < k1; ++k) {
      for (int32_t j = 0; j < ny; ++j) {
        for (int32_t i = 0; i < nx; ++i) {
          const size_t idx = size_t(k) * sz + size_t(j) * sy + size_t(i);
          if (cpu_face_solid(S.solid, nx, ny, i, j, k, axis)) {
            S.fwd[idx] = src[idx];
            continue;
          }
          const float fx = float(i) + ox, fy = float(j) + oy, fz = float(k) + oz;
          float v0[3], vm[3];
          sample_mac_vel_cpu(u.data(), v.data(), w.data(), nx, ny, nz, fx, fy, fz, v0);
          sample_mac_vel_cpu(u.data(), v.data(), w.data(), nx, ny, nz,
                             fx - 0.5f * dt * inv_dx * v0[0],
                             fy - 0.5f * dt * inv_dx * v0[1],
                             fz - 0.5f * dt * inv_dx * v0[2], vm);
          const float bx = fx - dt * inv_dx * vm[0] - ox;
          const float by = fy - dt * inv_dx * vm[1] - oy;
          const float bz = fz - dt * inv_dx * vm[2] - oz;
          if (bx < 0.0f || by < 0.0f || bz < 0.0f ||
              bx > float(nx - 1) || by > float(ny - 1) || bz > float(nz - 1))
          {
            S.fwd[idx] = ambient_val;
          }
          else {
            S.fwd[idx] = sample_trilinear(src.data(), nx, ny, nz, bx, by, bz);
          }
        }
      }
    }
  }, 1);

  if (!use_bfecc) {
    dst.swap(S.fwd);
    return;
  }

  /* RK2 forward trace for BFECC error estimate -> S.bwd. */
  angelo_gpu_sim::parallel_for(nz, [&](int32_t k0, int32_t k1) {
    for (int32_t k = k0; k < k1; ++k) {
      for (int32_t j = 0; j < ny; ++j) {
        for (int32_t i = 0; i < nx; ++i) {
          const size_t idx = size_t(k) * sz + size_t(j) * sy + size_t(i);
          if (cpu_face_solid(S.solid, nx, ny, i, j, k, axis)) {
            S.bwd[idx] = src[idx];
            continue;
          }
          const float fx = float(i) + ox, fy = float(j) + oy, fz = float(k) + oz;
          float v0[3], vm[3];
          sample_mac_vel_cpu(u.data(), v.data(), w.data(), nx, ny, nz, fx, fy, fz, v0);
          sample_mac_vel_cpu(u.data(), v.data(), w.data(), nx, ny, nz,
                             fx + 0.5f * dt * inv_dx * v0[0],
                             fy + 0.5f * dt * inv_dx * v0[1],
                             fz + 0.5f * dt * inv_dx * v0[2], vm);
          S.bwd[idx] = sample_trilinear(S.fwd.data(), nx, ny, nz,
                                        fx + dt * inv_dx * vm[0] - ox,
                                        fy + dt * inv_dx * vm[1] - oy,
                                        fz + dt * inv_dx * vm[2] - oz);
        }
      }
    }
  }, 1);

  /* Bounded BFECC correction clamped against the EXACT RK2 departure stencil extrema. */
  angelo_gpu_sim::parallel_for(nz, [&](int32_t k0, int32_t k1) {
    for (int32_t k = k0; k < k1; ++k) {
      for (int32_t j = 0; j < ny; ++j) {
        for (int32_t i = 0; i < nx; ++i) {
          const size_t idx = size_t(k) * sz + size_t(j) * sy + size_t(i);
          if (cpu_face_solid(S.solid, nx, ny, i, j, k, axis)) {
            dst[idx] = src[idx];
            continue;
          }
          const float fx = float(i) + ox, fy = float(j) + oy, fz = float(k) + oz;
          float v0[3], vm[3];
          sample_mac_vel_cpu(u.data(), v.data(), w.data(), nx, ny, nz, fx, fy, fz, v0);
          sample_mac_vel_cpu(u.data(), v.data(), w.data(), nx, ny, nz,
                             fx - 0.5f * dt * inv_dx * v0[0],
                             fy - 0.5f * dt * inv_dx * v0[1],
                             fz - 0.5f * dt * inv_dx * v0[2], vm);
          const float bx = fx - dt * inv_dx * vm[0] - ox;
          const float by = fy - dt * inv_dx * vm[1] - oy;
          const float bz = fz - dt * inv_dx * vm[2] - oz;
          if (bx < 0.0f || by < 0.0f || bz < 0.0f ||
              bx > float(nx - 1) || by > float(ny - 1) || bz > float(nz - 1))
          {
            dst[idx] = S.fwd[idx];
            continue;
          }
          float lo = 0.0f, hi = 0.0f;
          sample_minmax(src.data(), nx, ny, nz, bx, by, bz, lo, hi);
          const float corr = S.fwd[idx] + 0.5f * (src[idx] - S.bwd[idx]);
          dst[idx] = clampf(corr, lo, hi);
        }
      }
    }
  }, 1);
}

/* Implicit Jacobi Helmholtz viscous diffusion: (I - nu*dt*Laplacian) vel = rhs.
 * Uniform jets are exact fixed points (zero spurious ambient damping). */
static void cpu_visc_diffuse(AngeloAirflowSim &S,
                             std::vector<float> &vel,
                             std::vector<float> &tmp,
                             float visc_alpha,
                             int32_t axis)
{
  const int32_t nx = S.desc.nx, ny = S.desc.ny, nz = S.desc.nz;
  const size_t sy = size_t(nx), sz = size_t(nx) * size_t(ny);
  const std::vector<float> &rhs = vel;
  std::vector<float> *cur = &vel;
  std::vector<float> *dst = &tmp;
  for (int it = 0; it < 6; ++it) {
    const std::vector<float> &c = *cur;
    std::vector<float> &d = *dst;
    angelo_gpu_sim::parallel_for(nz, [&](int32_t k0, int32_t k1) {
      for (int32_t k = k0; k < k1; ++k) {
        for (int32_t j = 0; j < ny; ++j) {
          for (int32_t i = 0; i < nx; ++i) {
            const size_t idx = size_t(k) * sz + size_t(j) * sy + size_t(i);
            if (i <= 0 || j <= 0 || k <= 0 || i >= nx - 1 || j >= ny - 1 || k >= nz - 1 ||
                cpu_face_solid(S.solid, nx, ny, i, j, k, axis))
            {
              d[idx] = c[idx];
              continue;
            }
            float sum_n = 0.0f, cnt = 0.0f;
            if (!cpu_face_solid(S.solid, nx, ny, i + 1, j, k, axis)) { sum_n += c[idx + 1]; cnt += 1.0f; }
            if (!cpu_face_solid(S.solid, nx, ny, i - 1, j, k, axis)) { sum_n += c[idx - 1]; cnt += 1.0f; }
            if (!cpu_face_solid(S.solid, nx, ny, i, j + 1, k, axis)) { sum_n += c[idx + sy]; cnt += 1.0f; }
            if (!cpu_face_solid(S.solid, nx, ny, i, j - 1, k, axis)) { sum_n += c[idx - sy]; cnt += 1.0f; }
            if (!cpu_face_solid(S.solid, nx, ny, i, j, k + 1, axis)) { sum_n += c[idx + sz]; cnt += 1.0f; }
            if (!cpu_face_solid(S.solid, nx, ny, i, j, k - 1, axis)) { sum_n += c[idx - sz]; cnt += 1.0f; }
            d[idx] = (rhs[idx] + visc_alpha * sum_n) / (1.0f + visc_alpha * cnt);
          }
        }
      }
    }, 1);
    if (it == 0) {
      cur = dst;
      dst = &S.fwd;
    }
    else {
      std::swap(cur, dst);
    }
  }
  if (cur != &vel) {
    vel.swap(*cur);
  }
}

static void cpu_fluid_step(AngeloAirflowSim &S,
                           const AngeloAirflowGpuStepArgs &args,
                           float &out_max_div,
                           float &out_residual)
{
  const int32_t nx = S.desc.nx, ny = S.desc.ny, nz = S.desc.nz;
  const size_t sy = size_t(nx), sz = size_t(nx) * size_t(ny);
  const float dx = args.dx;
  const float inv_dx = 1.0f / dx;
  const float inv_2dx = 0.5f / dx;
  const float dt = args.dt;
  const float rho = std::max(1e-4f, args.rho);
  const int32_t piters = clampi(args.pressure_iters, 8, 120);
  const bool use_bfecc = (args.use_bfecc != 0);
  const float visc_alpha = std::max(0.0f, args.viscosity) * dt * inv_dx * inv_dx;

  const bool proj_only = (args.project_only != 0);
  const int32_t subs = proj_only ? 1 : clampi(args.substeps, 1, 128);
  for (int32_t sub = 0; sub < subs; ++sub) {
    /* 1. Staggered-MAC RK2/BFECC velocity advection + implicit Jacobi viscous diffusion. */
    if (!proj_only) {
      cpu_advect_component(S, S.u, S.u_tmp, S.u, S.v, S.w, dt, use_bfecc, args.ambient_wind[0], 0);
      cpu_advect_component(S, S.v, S.v_tmp, S.u, S.v, S.w, dt, use_bfecc, args.ambient_wind[1], 1);
      cpu_advect_component(S, S.w, S.w_tmp, S.u, S.v, S.w, dt, use_bfecc, args.ambient_wind[2], 2);
      S.u.swap(S.u_tmp);
      S.v.swap(S.v_tmp);
      S.w.swap(S.w_tmp);
      if (visc_alpha > 1e-8f) {
        cpu_visc_diffuse(S, S.u, S.u_tmp, visc_alpha, 0);
        cpu_visc_diffuse(S, S.v, S.v_tmp, visc_alpha, 1);
        cpu_visc_diffuse(S, S.w, S.w_tmp, visc_alpha, 2);
      }
    }

    /* Apply per-substep nozzle forcing, domain rim relaxation, solid walls & directional sheet faces. */
    angelo_gpu_sim::parallel_for(nz, [&](int32_t k0, int32_t k1) {
      for (int32_t k = k0; k < k1; ++k) {
        for (int32_t j = 0; j < ny; ++j) {
          for (int32_t i = 0; i < nx; ++i) {
            const size_t idx = size_t(k) * sz + size_t(j) * sy + size_t(i);
            if (S.solid[idx]) {
              S.u[idx] = S.solid_u[idx];
              S.v[idx] = S.solid_v[idx];
              S.w[idx] = S.solid_w[idx];
              continue;
            }
            if (!proj_only) {
              if (i == 0 || j == 0 || k == 0 || i == nx - 1 || j == ny - 1 || k == nz - 1) {
                S.u[idx] = args.ambient_wind[0] + (S.u[idx] - args.ambient_wind[0]) * 0.85f;
                S.v[idx] = args.ambient_wind[1] + (S.v[idx] - args.ambient_wind[1]) * 0.85f;
                S.w[idx] = args.ambient_wind[2] + (S.w[idx] - args.ambient_wind[2]) * 0.85f;
              }
              const float nw = S.noz_w[idx];
              if (nw > 1e-6f) {
                const float alpha = clampf(nw, 0.0f, 1.0f);
                S.u[idx] += alpha * (S.noz_u[idx] - S.u[idx]);
                S.v[idx] += alpha * (S.noz_v[idx] - S.v[idx]);
                S.w[idx] += alpha * (S.noz_wz[idx] - S.w[idx]);
              }
            }
            if (i > 0 && S.solid[idx - 1]) {
              S.u[idx] = S.solid_u[idx - 1];
            }
            else {
              const float ox = clampf(S.face_open_x[idx], 0.0f, 1.0f);
              if (ox < 0.9999f) S.u[idx] = ox * S.u[idx] + (1.0f - ox) * S.face_vel_x[idx];
            }
            if (j > 0 && S.solid[idx - sy]) {
              S.v[idx] = S.solid_v[idx - sy];
            }
            else {
              const float oy = clampf(S.face_open_y[idx], 0.0f, 1.0f);
              if (oy < 0.9999f) S.v[idx] = oy * S.v[idx] + (1.0f - oy) * S.face_vel_y[idx];
            }
            if (k > 0 && S.solid[idx - sz]) {
              S.w[idx] = S.solid_w[idx - sz];
            }
            else {
              const float oz = clampf(S.face_open_z[idx], 0.0f, 1.0f);
              if (oz < 0.9999f) S.w[idx] = oz * S.w[idx] + (1.0f - oz) * S.face_vel_z[idx];
            }
          }
        }
      }
    }, 1);

    /* 2. Optional bounded Fedkiw vorticity confinement on cell-centered MAC velocities. */
    if (!proj_only && args.vorticity > 1e-5f) {
      angelo_gpu_sim::parallel_for(nz, [&](int32_t k0, int32_t k1) {
        for (int32_t k = k0; k < k1; ++k) {
          for (int32_t j = 0; j < ny; ++j) {
            for (int32_t i = 0; i < nx; ++i) {
              const size_t idx = size_t(k) * sz + size_t(j) * sy + size_t(i);
              if (i <= 0 || j <= 0 || k <= 0 || i >= nx - 1 || j >= ny - 1 || k >= nz - 1 || S.solid[idx]) {
                S.wx[idx] = S.wy[idx] = S.wz[idx] = S.omag[idx] = 0.0f;
                continue;
              }
              auto uc = [&](size_t q) { return 0.5f * (S.u[q] + S.u[q + 1]); };
              auto vc = [&](size_t q) { return 0.5f * (S.v[q] + S.v[q + sy]); };
              auto wc = [&](size_t q) { return 0.5f * (S.w[q] + S.w[q + sz]); };
              const float ox = inv_2dx * ((wc(idx + sy) - wc(idx - sy)) - (vc(idx + sz) - vc(idx - sz)));
              const float oy = inv_2dx * ((uc(idx + sz) - uc(idx - sz)) - (wc(idx + 1) - wc(idx - 1)));
              const float oz = inv_2dx * ((vc(idx + 1) - vc(idx - 1)) - (uc(idx + sy) - uc(idx - sy)));
              S.wx[idx] = ox; S.wy[idx] = oy; S.wz[idx] = oz;
              S.omag[idx] = std::sqrt(ox * ox + oy * oy + oz * oz);
            }
          }
        }
      }, 1);

      const float eps_v = args.vorticity * dx * dt;
      angelo_gpu_sim::parallel_for(nz, [&](int32_t k0, int32_t k1) {
        for (int32_t k = k0; k < k1; ++k) {
          for (int32_t j = 0; j < ny; ++j) {
            for (int32_t i = 0; i < nx; ++i) {
              const size_t idx = size_t(k) * sz + size_t(j) * sy + size_t(i);
              if (i <= 1 || j <= 1 || k <= 1 || i >= nx - 2 || j >= ny - 2 || k >= nz - 2 || S.solid[idx]) {
                continue;
              }
              const float gx = inv_2dx * (S.omag[idx + 1] - S.omag[idx - 1]);
              const float gy = inv_2dx * (S.omag[idx + sy] - S.omag[idx - sy]);
              const float gz = inv_2dx * (S.omag[idx + sz] - S.omag[idx - sz]);
              const float gl = std::sqrt(gx * gx + gy * gy + gz * gz) + 1e-6f;
              const float nx_v = gx / gl, ny_v = gy / gl, nz_v = gz / gl;
              const float fx = ny_v * S.wz[idx] - nz_v * S.wy[idx];
              const float fy = nz_v * S.wx[idx] - nx_v * S.wz[idx];
              const float fz = nx_v * S.wy[idx] - ny_v * S.wx[idx];
              if (!S.solid[idx - 1] && S.face_open_x[idx] > 0.05f) S.u[idx] += S.face_open_x[idx] * clampf(eps_v * fx, -8.0f, 8.0f);
              if (!S.solid[idx - sy] && S.face_open_y[idx] > 0.05f) S.v[idx] += S.face_open_y[idx] * clampf(eps_v * fy, -8.0f, 8.0f);
              if (!S.solid[idx - sz] && S.face_open_z[idx] > 0.05f) S.w[idx] += S.face_open_z[idx] * clampf(eps_v * fz, -8.0f, 8.0f);
            }
          }
        }
      }, 1);
    }

    /* 3. Compute exact staggered MAC divergence. */
    angelo_gpu_sim::parallel_for(nz, [&](int32_t k0, int32_t k1) {
      for (int32_t k = k0; k < k1; ++k) {
        for (int32_t j = 0; j < ny; ++j) {
          for (int32_t i = 0; i < nx; ++i) {
            const size_t idx = size_t(k) * sz + size_t(j) * sy + size_t(i);
            if (i <= 0 || j <= 0 || k <= 0 || i >= nx - 1 || j >= ny - 1 || k >= nz - 1 || S.solid[idx]) {
              S.div[idx] = 0.0f;
              S.p[idx] = 0.0f;
              continue;
            }
            S.div[idx] = inv_dx * ((S.u[idx + 1] - S.u[idx]) +
                                   (S.v[idx + sy] - S.v[idx]) +
                                   (S.w[idx + sz] - S.w[idx]));
          }
        }
      }
    }, 1);

    /* 4. Physical-Pa Red-Black Gauss-Seidel SOR pressure solve with zero-leak directional sheet faces. */
    const float omega = 1.65f;
    const float rhs_scale = (rho * dx * dx) / std::max(1e-6f, dt);
    for (int32_t it = 0; it < piters; ++it) {
      for (int32_t color = 0; color < 2; ++color) {
        angelo_gpu_sim::parallel_for(nz, [&](int32_t k0, int32_t k1) {
          for (int32_t k = std::max(1, k0); k < std::min(nz - 1, k1); ++k) {
            for (int32_t j = 1; j < ny - 1; ++j) {
              const int32_t i_start = 1 + ((1 + k + j + color) & 1);
              for (int32_t i = i_start; i < nx - 1; i += 2) {
                const size_t idx = size_t(k) * sz + size_t(j) * sy + size_t(i);
                if (S.solid[idx]) {
                  S.p[idx] = 0.0f;
                  continue;
                }
                const float wxp = S.solid[idx + 1] ? 0.0f : clampf(S.face_open_x[idx + 1], 0.0f, 1.0f);
                const float wxm = S.solid[idx - 1] ? 0.0f : clampf(S.face_open_x[idx], 0.0f, 1.0f);
                const float wyp = S.solid[idx + sy] ? 0.0f : clampf(S.face_open_y[idx + sy], 0.0f, 1.0f);
                const float wym = S.solid[idx - sy] ? 0.0f : clampf(S.face_open_y[idx], 0.0f, 1.0f);
                const float wzp = S.solid[idx + sz] ? 0.0f : clampf(S.face_open_z[idx + sz], 0.0f, 1.0f);
                const float wzm = S.solid[idx - sz] ? 0.0f : clampf(S.face_open_z[idx], 0.0f, 1.0f);
                const float wsum = wxp + wxm + wyp + wym + wzp + wzm;
                if (wsum < 1e-6f) {
                  S.p[idx] = 0.0f;
                  continue;
                }
                const float psum = wxp * S.p[idx + 1] + wxm * S.p[idx - 1] +
                                   wyp * S.p[idx + sy] + wym * S.p[idx - sy] +
                                   wzp * S.p[idx + sz] + wzm * S.p[idx - sz];
                const float p_gs = (psum - S.div[idx] * rhs_scale) / wsum;
                S.p[idx] = S.p[idx] + omega * (p_gs - S.p[idx]);
              }
            }
          }
        }, 1);
      }
    }

    /* 5. Subtract physical-Pa MAC face pressure gradient (dt / (rho * dx)) across interior & outflow faces. */
    const float grad_scale = dt / std::max(1e-6f, rho * dx);
    angelo_gpu_sim::parallel_for(nz, [&](int32_t k0, int32_t k1) {
      for (int32_t k = std::max(1, k0); k < std::min(nz, k1); ++k) {
        for (int32_t j = 1; j < ny; ++j) {
          for (int32_t i = 1; i < nx; ++i) {
            const size_t idx = size_t(k) * sz + size_t(j) * sy + size_t(i);
            const bool in_jk = (j < ny - 1 && k < nz - 1);
            const bool in_ik = (i < nx - 1 && k < nz - 1);
            const bool in_ij = (i < nx - 1 && j < ny - 1);
            if (S.solid[idx]) {
              S.u[idx] = S.solid_u[idx];
              S.v[idx] = S.solid_v[idx];
              S.w[idx] = S.solid_w[idx];
              continue;
            }
            if (in_jk) {
              if (!S.solid[idx - 1]) {
                const float wx = clampf(S.face_open_x[idx], 0.0f, 1.0f);
                if (wx <= 1e-6f) S.u[idx] = S.face_vel_x[idx];
                else S.u[idx] -= wx * grad_scale * (S.p[idx] - S.p[idx - 1]);
              }
              else {
                S.u[idx] = S.solid_u[idx - 1];
              }
            }
            if (in_ik) {
              if (!S.solid[idx - sy]) {
                const float wy = clampf(S.face_open_y[idx], 0.0f, 1.0f);
                if (wy <= 1e-6f) S.v[idx] = S.face_vel_y[idx];
                else S.v[idx] -= wy * grad_scale * (S.p[idx] - S.p[idx - sy]);
              }
              else {
                S.v[idx] = S.solid_v[idx - sy];
              }
            }
            if (in_ij) {
              if (!S.solid[idx - sz]) {
                const float wz = clampf(S.face_open_z[idx], 0.0f, 1.0f);
                if (wz <= 1e-6f) S.w[idx] = S.face_vel_z[idx];
                else S.w[idx] -= wz * grad_scale * (S.p[idx] - S.p[idx - sz]);
              }
              else {
                S.w[idx] = S.solid_w[idx - sz];
              }
            }
          }
        }
      }
    }, 1);
  }

  /* Post-projection staggered MAC divergence & absolute+relative residual (identical to GPU backends). */
  float max_div_final = 0.0f;
  double rhs_norm2 = 0.0;
  double res_norm2 = 0.0;
  for (int32_t k = 1; k < nz - 1; ++k) {
    for (int32_t j = 1; j < ny - 1; ++j) {
      for (int32_t i = 1; i < nx - 1; ++i) {
        const size_t idx = size_t(k) * sz + size_t(j) * sy + size_t(i);
        if (S.solid[idx]) continue;
        const float post_d = inv_dx * ((S.u[idx + 1] - S.u[idx]) +
                                       (S.v[idx + sy] - S.v[idx]) +
                                       (S.w[idx + sz] - S.w[idx]));
        const float ad = std::fabs(post_d);
        if (ad > max_div_final) max_div_final = ad;
        rhs_norm2 += double(S.div[idx]) * double(S.div[idx]);
        res_norm2 += double(post_d) * double(post_d);
      }
    }
  }
  out_max_div = max_div_final;
  out_residual = (rhs_norm2 > 1e-12) ? float(std::sqrt(res_norm2 / rhs_norm2))
                                     : (max_div_final > 1e-5f ? float(std::sqrt(res_norm2)) : 0.0f);
}

/* Exact axis-aligned dual segment vs triangle intersection (conservative thin-sheet MAC face rasterizer).
 * Tests segment along `axis` (0=X, 1=Y, 2=Z) at transverse coordinate (t1, t2) spanning [s_lo, s_hi]. */
static inline bool axis_segment_hits_tri(int32_t axis,
                                         float t1, float t2,
                                         float s_lo, float s_hi,
                                         const float a[3], const float b[3], const float c[3])
{
  const int32_t a1 = (axis == 0) ? 1 : 0;
  const int32_t a2 = (axis == 2) ? 1 : 2;
  const float e1x = b[a1] - a[a1], e1y = b[a2] - a[a2];
  const float e2x = c[a1] - a[a1], e2y = c[a2] - a[a2];
  const float det = e1x * e2y - e1y * e2x;
  if (std::fabs(det) < 1e-14f) return false;
  const float inv = 1.0f / det;
  const float px = t1 - a[a1], py = t2 - a[a2];
  const float u = (px * e2y - py * e2x) * inv;
  const float v = (e1x * py - e1y * px) * inv;
  const float eps_b = 1e-4f;
  if (u < -eps_b || v < -eps_b || (u + v) > 1.0f + eps_b) return false;
  const float s_hit = a[axis] + u * (b[axis] - a[axis]) + v * (c[axis] - a[axis]);
  return s_hit >= s_lo && s_hit <= s_hi;
}

}  // namespace

extern "C" {

ANGELO_GPUSIM_API int32_t angelo_airflow_backend_caps(AngeloAirflowBackendCaps *out)
{
  if (!out) return ANGELO_AIRFLOW_ERR_INVALID_ARG;
  std::memset(out, 0, sizeof(*out));
  out->struct_size = uint32_t(sizeof(*out));
  out->abi_version = ANGELO_AIRFLOW_ABI_VERSION;
  out->max_grid_axis = kMaxAxis;
  out->max_total_cells = kMaxTotalCells;
  out->supports_two_way = 1;

  AngeloGpuSimBackendInfoV2 base_info{};
  angelo_gpu_sim_backend_info_v2(&base_info);
  if (base_info.device_name[0] != '\0') {
    std::strncpy(out->device_name, base_info.device_name, sizeof(out->device_name) - 1);
  }
  else {
    std::strncpy(out->device_name, "CPU", sizeof(out->device_name) - 1);
  }

#ifdef __APPLE__
  if (angelo_gpu_sim_metal_airflow_vtable() != nullptr) out->has_metal = 1;
#endif
#ifdef ANGELO_GPUSIM_HAS_CUDA
  if (angelo_gpu_sim_cuda_airflow_vtable() != nullptr) out->has_cuda = 1;
#endif
  if (angelo_gpu_sim_hip_airflow_vtable() != nullptr) out->has_hip = 1;
  if (angelo_gpu_sim_oneapi_airflow_vtable() != nullptr) out->has_oneapi = 1;

  if (out->has_metal) out->recommended_backend = ANGELO_GPUSIM_BACKEND_METAL;
  else if (out->has_cuda) out->recommended_backend = ANGELO_GPUSIM_BACKEND_CUDA;
  else if (out->has_hip) out->recommended_backend = ANGELO_GPUSIM_BACKEND_HIP;
  else if (out->has_oneapi) out->recommended_backend = ANGELO_GPUSIM_BACKEND_ONEAPI;
  else out->recommended_backend = ANGELO_GPUSIM_BACKEND_CPU;
  return ANGELO_AIRFLOW_OK;
}

ANGELO_GPUSIM_API AngeloAirflowSim *angelo_airflow_create(const AngeloAirflowDesc *desc,
                                                          int32_t backend)
{
  if (!desc) return nullptr;
  if (desc->struct_size != uint32_t(sizeof(AngeloAirflowDesc)) ||
      desc->abi_version != ANGELO_AIRFLOW_ABI_VERSION)
  {
    return nullptr;
  }
  if (desc->nx < 8 || desc->ny < 8 || desc->nz < 8 ||
      desc->nx > kMaxAxis || desc->ny > kMaxAxis || desc->nz > kMaxAxis)
  {
    return nullptr;
  }
  const int64_t total = int64_t(desc->nx) * int64_t(desc->ny) * int64_t(desc->nz);
  if (total <= 0 || total > kMaxTotalCells) return nullptr;
  if (!std::isfinite(desc->dx) || desc->dx < 0.002f || desc->dx > 0.5f) return nullptr;
  if (!is_finite3(desc->domain_min) || !is_finite3(desc->ambient_wind)) return nullptr;
  if (!std::isfinite(desc->air_density) || desc->air_density < 0.0f ||
      !std::isfinite(desc->vorticity) || desc->vorticity < 0.0f ||
      !std::isfinite(desc->viscosity) || desc->viscosity < 0.0f ||
      !std::isfinite(desc->cloth_permeability) || !std::isfinite(desc->cloth_drag_coeff) ||
      !std::isfinite(desc->hair_drag_coeff) || !std::isfinite(desc->hair_sheltering) ||
      !std::isfinite(desc->max_accel_mps2) || !std::isfinite(desc->cfl_target))
  {
    return nullptr;
  }

  int32_t resolved_backend = ANGELO_GPUSIM_BACKEND_CPU;
  const AngeloAirflowBackendVTable *vt = resolve_airflow_gpu_vtable(backend, resolved_backend);
  if (resolved_backend < 0) {
    /* Explicit unavailable GPU backend -> refuse honestly (never silently downgrade). */
    return nullptr;
  }

  auto *S = new (std::nothrow) AngeloAirflowSim();
  if (!S) return nullptr;
  S->desc = *desc;
  if (S->desc.air_density <= 0.0f) S->desc.air_density = 1.225f;
  if (S->desc.substeps <= 0) S->desc.substeps = 2;
  if (S->desc.pressure_iters <= 0) S->desc.pressure_iters = 32;
  if (S->desc.cloth_drag_coeff <= 0.0f) S->desc.cloth_drag_coeff = 1.2f;
  if (S->desc.hair_drag_coeff <= 0.0f) S->desc.hair_drag_coeff = 1.1f;
  if (S->desc.max_accel_mps2 <= 0.0f) S->desc.max_accel_mps2 = 250.0f;
  if (S->desc.cfl_target <= 0.0f) S->desc.cfl_target = 0.75f;
  S->desc.cloth_permeability = clampf(S->desc.cloth_permeability, 0.0f, 1.0f);
  S->desc.hair_sheltering = clampf(S->desc.hair_sheltering, 0.0f, 1.0f);

  S->n3 = size_t(total);
  try {
    S->u.assign(S->n3, S->desc.ambient_wind[0]);
    S->v.assign(S->n3, S->desc.ambient_wind[1]);
    S->w.assign(S->n3, S->desc.ambient_wind[2]);
    S->u_tmp.assign(S->n3, 0.0f);
    S->v_tmp.assign(S->n3, 0.0f);
    S->w_tmp.assign(S->n3, 0.0f);
    S->fwd.assign(S->n3, 0.0f);
    S->bwd.assign(S->n3, 0.0f);
    S->div.assign(S->n3, 0.0f);
    S->p.assign(S->n3, 0.0f);
    S->p_tmp.assign(S->n3, 0.0f);
    S->wx.assign(S->n3, 0.0f);
    S->wy.assign(S->n3, 0.0f);
    S->wz.assign(S->n3, 0.0f);
    S->omag.assign(S->n3, 0.0f);
    S->solid.assign(S->n3, 0u);
    S->solid_u.assign(S->n3, 0.0f);
    S->solid_v.assign(S->n3, 0.0f);
    S->solid_w.assign(S->n3, 0.0f);
    S->face_open_x.assign(S->n3, 1.0f);
    S->face_open_y.assign(S->n3, 1.0f);
    S->face_open_z.assign(S->n3, 1.0f);
    S->face_vel_x.assign(S->n3, 0.0f);
    S->face_vel_y.assign(S->n3, 0.0f);
    S->face_vel_z.assign(S->n3, 0.0f);
    S->noz_w.assign(S->n3, 0.0f);
    S->noz_u.assign(S->n3, 0.0f);
    S->noz_v.assign(S->n3, 0.0f);
    S->noz_wz.assign(S->n3, 0.0f);
    S->strand_occ.assign(S->n3, 0.0f);
    S->rx_rem_u.assign(S->n3, 0.0);
    S->rx_rem_v.assign(S->n3, 0.0);
    S->rx_rem_w.assign(S->n3, 0.0);
  }
  catch (...) {
    delete S;
    return nullptr;
  }

  /* AUTO tries every available GPU backend in priority order before falling back to CPU. */
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO) {
    const int32_t order[4] = {
        ANGELO_GPUSIM_BACKEND_METAL,
        ANGELO_GPUSIM_BACKEND_CUDA,
        ANGELO_GPUSIM_BACKEND_HIP,
        ANGELO_GPUSIM_BACKEND_ONEAPI,
    };
    S->backend_used = ANGELO_GPUSIM_BACKEND_CPU;
    for (int32_t cand : order) {
      int32_t rb = -1;
      const AngeloAirflowBackendVTable *cvt = resolve_airflow_gpu_vtable(cand, rb);
      if (cvt && cvt->airflow_create) {
        AngeloAirflowGpuContext *ctx = cvt->airflow_create(&S->desc);
        if (ctx != nullptr) {
          S->gpu_ctx = ctx;
          S->gpu_vt = cvt;
          S->backend_used = rb;
          break;
        }
      }
    }
  }
  else if (vt != nullptr) {
    S->gpu_ctx = vt->airflow_create(&S->desc);
    if (S->gpu_ctx != nullptr) {
      S->gpu_vt = vt;
      S->backend_used = resolved_backend;
    }
    else {
      delete S;
      return nullptr;
    }
  }
  else {
    S->backend_used = ANGELO_GPUSIM_BACKEND_CPU;
  }
  return S;
}

ANGELO_GPUSIM_API void angelo_airflow_destroy(AngeloAirflowSim *sim)
{
  if (!sim) return;
  if (sim->gpu_vt && sim->gpu_vt->airflow_destroy && sim->gpu_ctx) {
    sim->gpu_vt->airflow_destroy(sim->gpu_ctx);
  }
  delete sim;
}

ANGELO_GPUSIM_API int32_t angelo_airflow_set_solid_mesh(AngeloAirflowSim *sim,
                                                        const float *collider_tris_xyz,
                                                        const float *collider_vel_xyz,
                                                        int32_t num_tris,
                                                        float wall_thickness_m)
{
  if (!sim || num_tris < 0 || !std::isfinite(wall_thickness_m) || wall_thickness_m < 0.0f) {
    return ANGELO_AIRFLOW_ERR_INVALID_ARG;
  }
  if (num_tris > 0 && !collider_tris_xyz) return ANGELO_AIRFLOW_ERR_INVALID_ARG;
  if (num_tris > 0 && (!all_finite_buf(collider_tris_xyz, size_t(num_tris) * 9) ||
                       !all_finite_buf(collider_vel_xyz, size_t(num_tris) * 3)))
  {
    return ANGELO_AIRFLOW_ERR_NONFINITE;
  }
  try {
  std::fill(sim->solid.begin(), sim->solid.end(), uint8_t(0));
  std::fill(sim->solid_u.begin(), sim->solid_u.end(), 0.0f);
  std::fill(sim->solid_v.begin(), sim->solid_v.end(), 0.0f);
  std::fill(sim->solid_w.begin(), sim->solid_w.end(), 0.0f);
  if (!collider_tris_xyz || num_tris <= 0) return ANGELO_AIRFLOW_OK;

  const int32_t nx = sim->desc.nx, ny = sim->desc.ny, nz = sim->desc.nz;
  const size_t sy = size_t(nx), sz = size_t(nx) * size_t(ny);
  const float dx = sim->desc.dx;
  const float inv_dx = 1.0f / dx;
  const float max_span = dx * float(std::max(nx, std::max(ny, nz)));
  const float thick = clampf(std::max(0.55f * dx, wall_thickness_m), 0.55f * dx, max_span);
  const float thick2 = thick * thick;

  /* 1. Rasterize surface shell band & partition triangles into manifold edge-connected mesh shells
   * so nested/overlapping/touching closed colliders (even sharing a vertex or seam edge) union cleanly
   * instead of merging shells and cancelling ray parity. */
  struct QKey {
    int64_t x, y, z;
    bool operator==(const QKey &o) const { return x == o.x && y == o.y && z == o.z; }
    bool operator<(const QKey &o) const {
      if (x != o.x) return x < o.x;
      if (y != o.y) return y < o.y;
      return z < o.z;
    }
  };
  struct QEdgeKey {
    QKey a, b;
    bool operator==(const QEdgeKey &o) const { return a == o.a && b == o.b; }
  };
  struct QEdgeKeyHash {
    size_t operator()(const QEdgeKey &k) const {
      auto hk = [](const QKey &q) -> uint64_t {
        return uint64_t(q.x) * 73856093ull ^ uint64_t(q.y) * 19349663ull ^ uint64_t(q.z) * 83492791ull;
      };
      uint64_t h = hk(k.a) ^ (hk(k.b) * 0x9e3779b97f4a7c15ull + 0x9e3779b97f4a7c15ull);
      return size_t(h ^ (h >> 33));
    }
  };
  struct QTriKey {
    QKey a, b, c;
    bool operator==(const QTriKey &o) const { return a == o.a && b == o.b && c == o.c; }
  };
  struct QTriKeyHash {
    size_t operator()(const QTriKey &k) const {
      auto hk = [](const QKey &q) -> uint64_t {
        return uint64_t(q.x) * 73856093ull ^ uint64_t(q.y) * 19349663ull ^ uint64_t(q.z) * 83492791ull;
      };
      uint64_t h = hk(k.a) ^ (hk(k.b) * 0x9e3779b97f4a7c15ull + 0x9e3779b97f4a7c15ull);
      h ^= hk(k.c) * 0xbf58476d1ce4e5b9ull + 0x9e3779b97f4a7c15ull + (h << 6) + (h >> 2);
      return size_t(h ^ (h >> 33));
    }
  };
  std::vector<int32_t> parent(static_cast<size_t>(num_tris));
  std::vector<uint8_t> tri_keep(static_cast<size_t>(num_tris), 0u);
  for (int32_t t = 0; t < num_tris; ++t) parent[size_t(t)] = t;
  auto uf_find = [&](int32_t x) -> int32_t {
    while (parent[size_t(x)] != x) {
      parent[size_t(x)] = parent[size_t(parent[size_t(x)])];
      x = parent[size_t(x)];
    }
    return x;
  };
  auto uf_union = [&](int32_t a, int32_t b) {
    int32_t ra = uf_find(a), rb = uf_find(b);
    if (ra != rb) parent[size_t(rb)] = ra;
  };
  std::unordered_set<QTriKey, QTriKeyHash> seen_tris;
  seen_tris.reserve(size_t(num_tris));
  std::unordered_map<QEdgeKey, std::vector<int32_t>, QEdgeKeyHash> edge_owners;
  edge_owners.reserve(size_t(num_tris) * 3);

  for (int32_t t = 0; t < num_tris; ++t) {
    const float *a = collider_tris_xyz + size_t(t) * 9;
    const float *b = a + 3;
    const float *c = a + 6;
    const float *pts[3] = {a, b, c};
    QKey qv[3];
    for (int v = 0; v < 3; ++v) {
      qv[v] = QKey{
          quantize_coord_i64(pts[v][0]),
          quantize_coord_i64(pts[v][1]),
          quantize_coord_i64(pts[v][2]),
      };
    }
    /* Deduplicate identical quantized triangles so duplicate coincident shells keep 2-manifold edge-union! */
    QKey qs[3] = {qv[0], qv[1], qv[2]};
    if (qs[1] < qs[0]) std::swap(qs[0], qs[1]);
    if (qs[2] < qs[1]) std::swap(qs[1], qs[2]);
    if (qs[1] < qs[0]) std::swap(qs[0], qs[1]);
    if (!seen_tris.insert(QTriKey{qs[0], qs[1], qs[2]}).second) {
      continue;
    }
    tri_keep[size_t(t)] = 1u;
    for (int e = 0; e < 3; ++e) {
      const QKey &q0 = qv[e];
      const QKey &q1 = qv[(e + 1) % 3];
      QEdgeKey ek = (q0 < q1) ? QEdgeKey{q0, q1} : QEdgeKey{q1, q0};
      edge_owners[ek].push_back(t);
    }
    const float tmin[3] = {
        std::min(a[0], std::min(b[0], c[0])) - thick,
        std::min(a[1], std::min(b[1], c[1])) - thick,
        std::min(a[2], std::min(b[2], c[2])) - thick,
    };
    const float tmax[3] = {
        std::max(a[0], std::max(b[0], c[0])) + thick,
        std::max(a[1], std::max(b[1], c[1])) + thick,
        std::max(a[2], std::max(b[2], c[2])) + thick,
    };
    const int32_t i0 = floor_clampi((tmin[0] - sim->desc.domain_min[0]) * inv_dx, 0, nx - 1);
    const int32_t j0 = floor_clampi((tmin[1] - sim->desc.domain_min[1]) * inv_dx, 0, ny - 1);
    const int32_t k0 = floor_clampi((tmin[2] - sim->desc.domain_min[2]) * inv_dx, 0, nz - 1);
    const int32_t i1 = ceil_clampi((tmax[0] - sim->desc.domain_min[0]) * inv_dx, 0, nx - 1);
    const int32_t j1 = ceil_clampi((tmax[1] - sim->desc.domain_min[1]) * inv_dx, 0, ny - 1);
    const int32_t k1 = ceil_clampi((tmax[2] - sim->desc.domain_min[2]) * inv_dx, 0, nz - 1);
    const float vx = collider_vel_xyz ? collider_vel_xyz[size_t(t) * 3 + 0] : 0.0f;
    const float vy = collider_vel_xyz ? collider_vel_xyz[size_t(t) * 3 + 1] : 0.0f;
    const float vz = collider_vel_xyz ? collider_vel_xyz[size_t(t) * 3 + 2] : 0.0f;
    for (int32_t k = k0; k <= k1; ++k) {
      const float pz = sim->desc.domain_min[2] + (float(k) + 0.5f) * dx;
      for (int32_t j = j0; j <= j1; ++j) {
        const float py = sim->desc.domain_min[1] + (float(j) + 0.5f) * dx;
        for (int32_t i = i0; i <= i1; ++i) {
          const float px = sim->desc.domain_min[0] + (float(i) + 0.5f) * dx;
          const float pt[3] = {px, py, pz};
          if (point_tri_dist_sq(pt, a, b, c) <= thick2) {
            const size_t idx = size_t(k) * sz + size_t(j) * sy + size_t(i);
            sim->solid[idx] = 1u;
            sim->solid_u[idx] = vx;
            sim->solid_v[idx] = vy;
            sim->solid_w[idx] = vz;
          }
        }
      }
    }
  }

  /* Union ONLY across exact 2-manifold edges (size == 2) AND track open/non-manifold components
   * so open shells (e.g. a 5-sided box missing a face) are NEVER falsely interior-filled! */
  std::unordered_set<int32_t> open_tris;
  for (const auto &ekv : edge_owners) {
    if (ekv.second.size() == 2) {
      uf_union(ekv.second[0], ekv.second[1]);
    }
    else {
      for (int32_t ti : ekv.second) open_tris.insert(ti);
    }
  }
  std::unordered_set<int32_t> open_roots;
  for (int32_t ti : open_tris) open_roots.insert(uf_find(ti));

  /* 2. Fill interior cells ONLY for strictly watertight closed collider components. */
  struct Comp {
    std::vector<float> tris;
    float bb_min[3] = {1e30f, 1e30f, 1e30f};
    float bb_max[3] = {-1e30f, -1e30f, -1e30f};
    double vel_sum[3] = {0.0, 0.0, 0.0};
    int32_t n_tris = 0;
  };
  std::unordered_map<int32_t, Comp> comps;
  for (int32_t t = 0; t < num_tris; ++t) {
    if (!tri_keep[size_t(t)]) continue;
    const int32_t root = uf_find(t);
    if (open_roots.count(root) != 0) continue;
    Comp &cp = comps[root];
    const float *tp = collider_tris_xyz + size_t(t) * 9;
    cp.tris.insert(cp.tris.end(), tp, tp + 9);
    for (int v = 0; v < 3; ++v) {
      for (int d = 0; d < 3; ++d) {
        cp.bb_min[d] = std::min(cp.bb_min[d], tp[v * 3 + d]);
        cp.bb_max[d] = std::max(cp.bb_max[d], tp[v * 3 + d]);
      }
    }
    if (collider_vel_xyz) {
      cp.vel_sum[0] += collider_vel_xyz[size_t(t) * 3 + 0];
      cp.vel_sum[1] += collider_vel_xyz[size_t(t) * 3 + 1];
      cp.vel_sum[2] += collider_vel_xyz[size_t(t) * 3 + 2];
    }
    cp.n_tris++;
  }
  for (const auto &kv : comps) {
    const Comp &cp = kv.second;
    if (cp.n_tris < 4) continue;
    const int32_t bi0 = floor_clampi((cp.bb_min[0] - sim->desc.domain_min[0]) * inv_dx, 1, nx - 2);
    const int32_t bj0 = floor_clampi((cp.bb_min[1] - sim->desc.domain_min[1]) * inv_dx, 1, ny - 2);
    const int32_t bk0 = floor_clampi((cp.bb_min[2] - sim->desc.domain_min[2]) * inv_dx, 1, nz - 2);
    const int32_t bi1 = ceil_clampi((cp.bb_max[0] - sim->desc.domain_min[0]) * inv_dx, 1, nx - 2);
    const int32_t bj1 = ceil_clampi((cp.bb_max[1] - sim->desc.domain_min[1]) * inv_dx, 1, ny - 2);
    const int32_t bk1 = ceil_clampi((cp.bb_max[2] - sim->desc.domain_min[2]) * inv_dx, 1, nz - 2);
    if (bk1 < bk0 || bj1 < bj0 || bi1 < bi0) continue;
    const float cvx = float(cp.vel_sum[0] / double(cp.n_tris));
    const float cvy = float(cp.vel_sum[1] / double(cp.n_tris));
    const float cvz = float(cp.vel_sum[2] / double(cp.n_tris));
    angelo_gpu_sim::parallel_for(bk1 - bk0 + 1, [&](int32_t r0, int32_t r1) {
      for (int32_t dk = r0; dk < r1; ++dk) {
        const int32_t k = bk0 + dk;
        const float pz = sim->desc.domain_min[2] + (float(k) + 0.5f) * dx;
        for (int32_t j = bj0; j <= bj1; ++j) {
          const float py = sim->desc.domain_min[1] + (float(j) + 0.5f) * dx;
          for (int32_t i = bi0; i <= bi1; ++i) {
            const size_t idx = size_t(k) * sz + size_t(j) * sy + size_t(i);
            if (sim->solid[idx]) continue;
            const float pt[3] = {sim->desc.domain_min[0] + (float(i) + 0.5f) * dx, py, pz};
            if (point_inside_closed_mesh(pt, cp.tris.data(), cp.n_tris, cp.bb_min, cp.bb_max)) {
              sim->solid[idx] = 1u;
              sim->solid_u[idx] = cvx;
              sim->solid_v[idx] = cvy;
              sim->solid_w[idx] = cvz;
            }
          }
        }
      }
    }, 1);
  }
  for (size_t idx = 0; idx < sim->n3; ++idx) {
    if (sim->solid[idx]) {
      sim->rx_rem_u[idx] = 0.0;
      sim->rx_rem_v[idx] = 0.0;
      sim->rx_rem_w[idx] = 0.0;
    }
  }
  return ANGELO_AIRFLOW_OK;
  }
  catch (...) {
    return ANGELO_AIRFLOW_ERR_DEVICE_FAIL;
  }
}

ANGELO_GPUSIM_API int32_t angelo_airflow_set_nozzle_mesh(AngeloAirflowSim *sim,
                                                         int32_t slot,
                                                         const float *tris_xyz,
                                                         int32_t num_tris)
{
  if (!sim || slot < 0 || slot >= kMaxNozzleMeshes) return ANGELO_AIRFLOW_ERR_INVALID_ARG;
  try {
    auto &ns = sim->nozzle_meshes[slot];
    ns.tris.clear();
    ns.num_tris = 0;
    if (!tris_xyz || num_tris <= 0) return ANGELO_AIRFLOW_OK;
    if (num_tris < 4) return ANGELO_AIRFLOW_ERR_INVALID_ARG;
    if (!all_finite_buf(tris_xyz, size_t(num_tris) * 9)) return ANGELO_AIRFLOW_ERR_NONFINITE;
    ns.tris.assign(tris_xyz, tris_xyz + size_t(num_tris) * 9);
    ns.num_tris = num_tris;
    ns.bb_min[0] = ns.bb_min[1] = ns.bb_min[2] = 1e30f;
    ns.bb_max[0] = ns.bb_max[1] = ns.bb_max[2] = -1e30f;
    for (int32_t t = 0; t < num_tris * 3; ++t) {
      const float *p = tris_xyz + size_t(t) * 3;
      for (int d = 0; d < 3; ++d) {
        ns.bb_min[d] = std::min(ns.bb_min[d], p[d]);
        ns.bb_max[d] = std::max(ns.bb_max[d], p[d]);
      }
    }
    return ANGELO_AIRFLOW_OK;
  }
  catch (...) {
    return ANGELO_AIRFLOW_ERR_DEVICE_FAIL;
  }
}

ANGELO_GPUSIM_API int32_t angelo_airflow_snapshot(AngeloAirflowSim *sim)
{
  if (!sim) return ANGELO_AIRFLOW_ERR_INVALID_ARG;
  try {
    sim->snap_u = sim->u;
    sim->snap_v = sim->v;
    sim->snap_w = sim->w;
    sim->snap_p = sim->p;
    sim->snap_solid = sim->solid;
    sim->snap_solid_u = sim->solid_u;
    sim->snap_solid_v = sim->solid_v;
    sim->snap_solid_w = sim->solid_w;
    sim->snap_fox = sim->face_open_x;
    sim->snap_foy = sim->face_open_y;
    sim->snap_foz = sim->face_open_z;
    sim->snap_fvx = sim->face_vel_x;
    sim->snap_fvy = sim->face_vel_y;
    sim->snap_fvz = sim->face_vel_z;
    sim->snap_rx_rem_u = sim->rx_rem_u;
    sim->snap_rx_rem_v = sim->rx_rem_v;
    sim->snap_rx_rem_w = sim->rx_rem_w;
    sim->has_snapshot = true;
    return ANGELO_AIRFLOW_OK;
  }
  catch (...) {
    return ANGELO_AIRFLOW_ERR_DEVICE_FAIL;
  }
}

ANGELO_GPUSIM_API int32_t angelo_airflow_restore(AngeloAirflowSim *sim)
{
  if (!sim) return ANGELO_AIRFLOW_ERR_INVALID_ARG;
  if (!sim->has_snapshot) return ANGELO_AIRFLOW_ERR_NO_SNAPSHOT;
  try {
    sim->u = sim->snap_u;
    sim->v = sim->snap_v;
    sim->w = sim->snap_w;
    sim->p = sim->snap_p;
    sim->solid = sim->snap_solid;
    sim->solid_u = sim->snap_solid_u;
    sim->solid_v = sim->snap_solid_v;
    sim->solid_w = sim->snap_solid_w;
    sim->face_open_x = sim->snap_fox;
    sim->face_open_y = sim->snap_foy;
    sim->face_open_z = sim->snap_foz;
    sim->face_vel_x = sim->snap_fvx;
    sim->face_vel_y = sim->snap_fvy;
    sim->face_vel_z = sim->snap_fvz;
    sim->rx_rem_u = sim->snap_rx_rem_u;
    sim->rx_rem_v = sim->snap_rx_rem_v;
    sim->rx_rem_w = sim->snap_rx_rem_w;
    return ANGELO_AIRFLOW_OK;
  }
  catch (...) {
    return ANGELO_AIRFLOW_ERR_DEVICE_FAIL;
  }
}

ANGELO_GPUSIM_API int32_t angelo_airflow_step_coupled(
    AngeloAirflowSim *sim,
    const AngeloAirflowStepParams *params,
    const AngeloAirflowNozzle *nozzles,
    int32_t num_nozzles,
    const float *cloth_pos_xyz,
    const float *cloth_vel_xyz,
    const int32_t *cloth_tris,
    const float *cloth_vert_mass,
    int32_t num_cloth_verts,
    int32_t num_cloth_tris,
    const float *strand_pos_xyz,
    const float *strand_vel_xyz,
    const int32_t *strand_segs,
    const float *strand_diam_m,
    const float *strand_vert_mass,
    int32_t num_strand_pts,
    int32_t num_strand_segs,
    float *out_cloth_pull_mps2,
    float *out_strand_pull_mps2,
    float *out_strand_breeze_mps,
    AngeloAirflowStats *out_stats)
{
  if (!sim || !params) return ANGELO_AIRFLOW_ERR_INVALID_ARG;
  if (params->struct_size != uint32_t(sizeof(AngeloAirflowStepParams))) {
    return ANGELO_AIRFLOW_ERR_INVALID_ARG;
  }
  if (!std::isfinite(params->frame_dt) || params->frame_dt <= 1e-6f || params->frame_dt > 1.0f) {
    return ANGELO_AIRFLOW_ERR_INVALID_ARG;
  }
  if (num_nozzles < 0 || (num_nozzles > 0 && !nozzles)) {
    return ANGELO_AIRFLOW_ERR_INVALID_ARG;
  }
  if (params->use_wind_override && !is_finite3(params->ambient_wind)) {
    return ANGELO_AIRFLOW_ERR_INVALID_ARG;
  }
  if (!std::isfinite(params->air_density_override) || !std::isfinite(params->vorticity_override)) {
    return ANGELO_AIRFLOW_ERR_INVALID_ARG;
  }
  if (num_cloth_verts < 0 || num_cloth_tris < 0 || num_strand_pts < 0 || num_strand_segs < 0) {
    return ANGELO_AIRFLOW_ERR_INVALID_ARG;
  }
  if ((num_cloth_verts > 0 && (!all_finite_buf(cloth_pos_xyz, size_t(num_cloth_verts) * 3) ||
                               !all_finite_buf(cloth_vel_xyz, size_t(num_cloth_verts) * 3) ||
                               !all_finite_buf(cloth_vert_mass, size_t(num_cloth_verts)))) ||
      (num_strand_pts > 0 && (!all_finite_buf(strand_pos_xyz, size_t(num_strand_pts) * 3) ||
                              !all_finite_buf(strand_vel_xyz, size_t(num_strand_pts) * 3) ||
                              !all_finite_buf(strand_diam_m, size_t(num_strand_pts)) ||
                              !all_finite_buf(strand_vert_mass, size_t(num_strand_pts)))))
  {
    return ANGELO_AIRFLOW_ERR_NONFINITE;
  }
  if (strand_diam_m && num_strand_pts > 0) {
    for (int32_t pi = 0; pi < num_strand_pts; ++pi) {
      if (!(strand_diam_m[pi] > 0.0f)) return ANGELO_AIRFLOW_ERR_INVALID_ARG;
    }
  }
  try {
  const auto t_start = std::chrono::steady_clock::now();

  const int32_t nx = sim->desc.nx, ny = sim->desc.ny, nz = sim->desc.nz;
  const size_t sy = size_t(nx), sz = size_t(nx) * size_t(ny);
  const float dx = sim->desc.dx;
  const float inv_dx = 1.0f / dx;
  const double cell_vol = double(dx) * double(dx) * double(dx);
  const float rho = (params->air_density_override > 0.0f) ? params->air_density_override : sim->desc.air_density;
  const double m_cell_d = std::max(1e-18, double(rho) * cell_vol);
  const float vort = (params->vorticity_override >= 0.0f) ? params->vorticity_override : sim->desc.vorticity;
  const bool two_way = (params->two_way_override >= 0) ? (params->two_way_override != 0) : (sim->desc.two_way != 0);
  const float amb[3] = {
      params->use_wind_override ? params->ambient_wind[0] : sim->desc.ambient_wind[0],
      params->use_wind_override ? params->ambient_wind[1] : sim->desc.ambient_wind[1],
      params->use_wind_override ? params->ambient_wind[2] : sim->desc.ambient_wind[2],
  };

  if (out_cloth_pull_mps2 && num_cloth_verts > 0) {
    std::memset(out_cloth_pull_mps2, 0, size_t(num_cloth_verts) * 3 * sizeof(float));
  }
  if (out_strand_pull_mps2 && num_strand_pts > 0) {
    std::memset(out_strand_pull_mps2, 0, size_t(num_strand_pts) * 3 * sizeof(float));
  }
  if (out_strand_breeze_mps && num_strand_pts > 0) {
    std::memset(out_strand_breeze_mps, 0, size_t(num_strand_pts) * 3 * sizeof(float));
  }

  /* 1. Rasterize active nozzles (including analytic tangential swirl_rad_s) into per-substep forcing buffers. */
  std::fill(sim->noz_w.begin(), sim->noz_w.end(), 0.0f);
  std::fill(sim->noz_u.begin(), sim->noz_u.end(), 0.0f);
  std::fill(sim->noz_v.begin(), sim->noz_v.end(), 0.0f);
  std::fill(sim->noz_wz.begin(), sim->noz_wz.end(), 0.0f);

  for (int32_t ni = 0; ni < num_nozzles; ++ni) {
    const AngeloAirflowNozzle &nz_cfg = nozzles[ni];
    if (!nz_cfg.active) continue;
    float inv_m[12];
    float det = 0.0f;
    if (!invert_affine_3x4(nz_cfg.xform_row_major, inv_m, det)) {
      return ANGELO_AIRFLOW_ERR_INVALID_ARG;
    }
    if (!is_finite3(nz_cfg.velocity_mps) || !is_finite3(nz_cfg.linear_vel_mps) ||
        !std::isfinite(nz_cfg.strength) || !std::isfinite(nz_cfg.swirl_rad_s))
    {
      return ANGELO_AIRFLOW_ERR_INVALID_ARG;
    }
    float jet_w[3] = {nz_cfg.velocity_mps[0], nz_cfg.velocity_mps[1], nz_cfg.velocity_mps[2]};
    if (nz_cfg.velocity_space == ANGELO_AIRFLOW_SPACE_LOCAL) {
      rotation_transform_vec(nz_cfg.xform_row_major, nz_cfg.velocity_mps, jet_w);
    }
    if (nz_cfg.inherit_motion) {
      jet_w[0] += nz_cfg.linear_vel_mps[0];
      jet_w[1] += nz_cfg.linear_vel_mps[1];
      jet_w[2] += nz_cfg.linear_vel_mps[2];
    }
    if (nz_cfg.strength <= 0.0f) continue;
    const float str = clampf(nz_cfg.strength, 0.0f, 1.0f);
    const float fall = clampf(nz_cfg.falloff, 0.0f, 1.0f);
    const float rad = std::max(dx * 0.6f, nz_cfg.radius_m);
    const float len_m = std::max(dx, nz_cfg.length_m);
    const float slot_h = std::max(dx * 0.6f, nz_cfg.slot_height_m);
    const float tan_spread = std::tan(clampf(nz_cfg.spread_rad, 0.0f, 1.35f));
    const float swirl = clampf(nz_cfg.swirl_rad_s, -200.0f, 200.0f);

    const NozzleMeshSlot *mslot = nullptr;
    if (nz_cfg.shape == ANGELO_AIRFLOW_NOZZLE_MESH) {
      if (nz_cfg.mesh_slot < 0 || nz_cfg.mesh_slot >= kMaxNozzleMeshes ||
          sim->nozzle_meshes[nz_cfg.mesh_slot].num_tris < 4)
      {
        return ANGELO_AIRFLOW_ERR_INVALID_ARG;
      }
      mslot = &sim->nozzle_meshes[nz_cfg.mesh_slot];
    }

    angelo_gpu_sim::parallel_for(nz, [&](int32_t k0, int32_t k1) {
      for (int32_t k = k0; k < k1; ++k) {
        const float pz = sim->desc.domain_min[2] + (float(k) + 0.5f) * dx;
        for (int32_t j = 0; j < ny; ++j) {
          const float py = sim->desc.domain_min[1] + (float(j) + 0.5f) * dx;
          for (int32_t i = 0; i < nx; ++i) {
            const size_t idx = size_t(k) * sz + size_t(j) * sy + size_t(i);
            if (sim->solid[idx]) continue;
            const float px = sim->desc.domain_min[0] + (float(i) + 0.5f) * dx;
            const float lx = inv_m[0] * px + inv_m[1] * py + inv_m[2] * pz + inv_m[3];
            const float ly = inv_m[4] * px + inv_m[5] * py + inv_m[6] * pz + inv_m[7];
            const float lz = inv_m[8] * px + inv_m[9] * py + inv_m[10] * pz + inv_m[11];

            float w_cell = 0.0f;
            bool allow_swirl = false;
            if (nz_cfg.shape == ANGELO_AIRFLOW_NOZZLE_CONE) {
              if (lz >= 0.0f && lz <= len_m) {
                const float r_here = rad + lz * tan_spread;
                const float r_xy = std::hypot(lx, ly);
                if (r_xy <= r_here) {
                  const float u_r = r_xy / std::max(1e-5f, r_here);
                  const float radial_w = (fall > 1e-4f && u_r > 1.0f - fall)
                                             ? clampf((1.0f - u_r) / fall, 0.0f, 1.0f)
                                             : 1.0f;
                  const float axial_w = 1.0f - 0.35f * (lz / len_m);
                  w_cell = str * radial_w * axial_w;
                  allow_swirl = true;
                }
              }
            }
            else if (nz_cfg.shape == ANGELO_AIRFLOW_NOZZLE_DISK) {
              const float half_t = std::max(dx * 0.75f, 0.5f * len_m);
              const float r_xy = std::hypot(lx, ly);
              if (std::fabs(lz) <= half_t && r_xy <= rad) {
                const float u_r = r_xy / std::max(1e-5f, rad);
                const float radial_w = (fall > 1e-4f && u_r > 1.0f - fall)
                                           ? clampf((1.0f - u_r) / fall, 0.0f, 1.0f)
                                           : 1.0f;
                w_cell = str * radial_w;
                allow_swirl = true;
              }
            }
            else if (nz_cfg.shape == ANGELO_AIRFLOW_NOZZLE_SLOT) {
              if (lz >= 0.0f && lz <= len_m && std::fabs(lx) <= rad && std::fabs(ly) <= slot_h) {
                const float u_x = std::fabs(lx) / std::max(1e-5f, rad);
                const float u_y = std::fabs(ly) / std::max(1e-5f, slot_h);
                const float u_max = std::max(u_x, u_y);
                const float edge_w = (fall > 1e-4f && u_max > 1.0f - fall)
                                         ? clampf((1.0f - u_max) / fall, 0.0f, 1.0f)
                                         : 1.0f;
                w_cell = str * edge_w;
              }
            }
            else if (mslot != nullptr) {
              const float lp[3] = {lx, ly, lz};
              if (point_inside_closed_mesh(lp, mslot->tris.data(), mslot->num_tris, mslot->bb_min, mslot->bb_max)) {
                w_cell = str;
              }
            }

            if (w_cell > 0.0f) {
              float v_cell[3] = {jet_w[0], jet_w[1], jet_w[2]};
              if (allow_swirl && std::fabs(swirl) > 1e-5f) {
                const float sw_loc[3] = {-ly * swirl, lx * swirl, 0.0f};
                float sw_w[3];
                rotation_transform_vec(nz_cfg.xform_row_major, sw_loc, sw_w);
                v_cell[0] += sw_w[0];
                v_cell[1] += sw_w[1];
                v_cell[2] += sw_w[2];
              }
              sim->noz_w[idx] += w_cell;
              sim->noz_u[idx] += w_cell * v_cell[0];
              sim->noz_v[idx] += w_cell * v_cell[1];
              sim->noz_wz[idx] += w_cell * v_cell[2];
            }
          }
        }
      }
    }, 1);
  }

  /* Normalize per-cell nozzle target velocities (applied per substep inside CPU & GPU fluid loops). */
  int32_t nozzle_cells = 0;
  float u_peak = std::sqrt(amb[0] * amb[0] + amb[1] * amb[1] + amb[2] * amb[2]);
  for (size_t idx = 0; idx < sim->n3; ++idx) {
    if (sim->noz_w[idx] > 1e-6f && !sim->solid[idx]) {
      nozzle_cells++;
      const float inv_w = 1.0f / sim->noz_w[idx];
      sim->noz_u[idx] *= inv_w;
      sim->noz_v[idx] *= inv_w;
      sim->noz_wz[idx] *= inv_w;
      const float nsp = std::sqrt(sim->noz_u[idx] * sim->noz_u[idx] +
                                  sim->noz_v[idx] * sim->noz_v[idx] +
                                  sim->noz_wz[idx] * sim->noz_wz[idx]);
      if (nsp > u_peak) u_peak = nsp;
    }
    else {
      sim->noz_w[idx] = 0.0f;
      sim->noz_u[idx] = sim->noz_v[idx] = sim->noz_wz[idx] = 0.0f;
    }
  }

  /* 2. Conservative directional triangle-to-MAC-face rasterization for thin-sheet blocking
   *    (zero holes at ANY cloth tessellation; permeability=0 yields exact 0% through-sheet flux!). */
  std::fill(sim->face_open_x.begin(), sim->face_open_x.end(), 1.0f);
  std::fill(sim->face_open_y.begin(), sim->face_open_y.end(), 1.0f);
  std::fill(sim->face_open_z.begin(), sim->face_open_z.end(), 1.0f);
  std::fill(sim->face_vel_x.begin(), sim->face_vel_x.end(), 0.0f);
  std::fill(sim->face_vel_y.begin(), sim->face_vel_y.end(), 0.0f);
  std::fill(sim->face_vel_z.begin(), sim->face_vel_z.end(), 0.0f);
  std::fill(sim->strand_occ.begin(), sim->strand_occ.end(), 0.0f);
  const float perm = clampf(sim->desc.cloth_permeability, 0.0f, 1.0f);
  const float imperm = 1.0f - perm;
  int32_t coupled_cloth_cells = 0;
  int32_t coupled_strand_cells = 0;

  if (two_way && cloth_pos_xyz && cloth_tris && num_cloth_tris > 0 && num_cloth_verts > 0) {
    for (int32_t t = 0; t < num_cloth_tris; ++t) {
      const int32_t a = cloth_tris[size_t(t) * 3 + 0];
      const int32_t b = cloth_tris[size_t(t) * 3 + 1];
      const int32_t c = cloth_tris[size_t(t) * 3 + 2];
      if (a < 0 || b < 0 || c < 0 || a >= num_cloth_verts || b >= num_cloth_verts || c >= num_cloth_verts) {
        continue;
      }
      const float *pa = cloth_pos_xyz + size_t(a) * 3;
      const float *pb = cloth_pos_xyz + size_t(b) * 3;
      const float *pc = cloth_pos_xyz + size_t(c) * 3;
      const float vx = cloth_vel_xyz ? (cloth_vel_xyz[a * 3 + 0] + cloth_vel_xyz[b * 3 + 0] + cloth_vel_xyz[c * 3 + 0]) / 3.0f : 0.0f;
      const float vy = cloth_vel_xyz ? (cloth_vel_xyz[a * 3 + 1] + cloth_vel_xyz[b * 3 + 1] + cloth_vel_xyz[c * 3 + 1]) / 3.0f : 0.0f;
      const float vz = cloth_vel_xyz ? (cloth_vel_xyz[a * 3 + 2] + cloth_vel_xyz[b * 3 + 2] + cloth_vel_xyz[c * 3 + 2]) / 3.0f : 0.0f;
      const float vsp = std::sqrt(vx * vx + vy * vy + vz * vz);
      if (vsp > u_peak) u_peak = vsp;

      const float tmin[3] = {
          std::min(pa[0], std::min(pb[0], pc[0])),
          std::min(pa[1], std::min(pb[1], pc[1])),
          std::min(pa[2], std::min(pb[2], pc[2])),
      };
      const float tmax[3] = {
          std::max(pa[0], std::max(pb[0], pc[0])),
          std::max(pa[1], std::max(pb[1], pc[1])),
          std::max(pa[2], std::max(pb[2], pc[2])),
      };
      const int32_t i0 = floor_clampi((tmin[0] - sim->desc.domain_min[0]) * inv_dx - 1.0f, 1, nx - 1);
      const int32_t j0 = floor_clampi((tmin[1] - sim->desc.domain_min[1]) * inv_dx - 1.0f, 1, ny - 1);
      const int32_t k0 = floor_clampi((tmin[2] - sim->desc.domain_min[2]) * inv_dx - 1.0f, 1, nz - 1);
      const int32_t i1 = ceil_clampi((tmax[0] - sim->desc.domain_min[0]) * inv_dx + 1.0f, 1, nx - 1);
      const int32_t j1 = ceil_clampi((tmax[1] - sim->desc.domain_min[1]) * inv_dx + 1.0f, 1, ny - 1);
      const int32_t k1 = ceil_clampi((tmax[2] - sim->desc.domain_min[2]) * inv_dx + 1.0f, 1, nz - 1);

      for (int32_t k = k0; k <= k1; ++k) {
        const float cz = sim->desc.domain_min[2] + (float(k) + 0.5f) * dx;
        const float fz = sim->desc.domain_min[2] + float(k) * dx;
        for (int32_t j = j0; j <= j1; ++j) {
          const float cy = sim->desc.domain_min[1] + (float(j) + 0.5f) * dx;
          const float fy = sim->desc.domain_min[1] + float(j) * dx;
          for (int32_t i = i0; i <= i1; ++i) {
            const float cx = sim->desc.domain_min[0] + (float(i) + 0.5f) * dx;
            const float fx = sim->desc.domain_min[0] + float(i) * dx;
            const size_t idx = size_t(k) * sz + size_t(j) * sy + size_t(i);
            /* X-face at (fx, cy, cz): dual segment spans [fx - 0.5*dx, fx + 0.5*dx]. */
            if (j < ny - 1 && k < nz - 1 &&
                axis_segment_hits_tri(0, cy, cz, fx - 0.5f * dx, fx + 0.5f * dx, pa, pb, pc))
            {
              if (sim->face_open_x[idx] > perm) {
                if (sim->face_open_x[idx] >= 0.9999f) coupled_cloth_cells++;
                sim->face_open_x[idx] = perm;
                sim->face_vel_x[idx] = vx;
              }
            }
            /* Y-face at (cx, fy, cz): dual segment spans [fy - 0.5*dx, fy + 0.5*dx]. */
            if (i < nx - 1 && k < nz - 1 &&
                axis_segment_hits_tri(1, cx, cz, fy - 0.5f * dx, fy + 0.5f * dx, pa, pb, pc))
            {
              if (sim->face_open_y[idx] > perm) {
                if (sim->face_open_y[idx] >= 0.9999f) coupled_cloth_cells++;
                sim->face_open_y[idx] = perm;
                sim->face_vel_y[idx] = vy;
              }
            }
            /* Z-face at (cx, cy, fz): dual segment spans [fz - 0.5*dx, fz + 0.5*dx]. */
            if (i < nx - 1 && j < ny - 1 &&
                axis_segment_hits_tri(2, cx, cy, fz - 0.5f * dx, fz + 0.5f * dx, pa, pb, pc))
            {
              if (sim->face_open_z[idx] > perm) {
                if (sim->face_open_z[idx] >= 0.9999f) coupled_cloth_cells++;
                sim->face_open_z[idx] = perm;
                sim->face_vel_z[idx] = vz;
              }
            }
          }
        }
      }
    }
  }

  if (strand_pos_xyz && strand_segs && num_strand_segs > 0 && num_strand_pts > 0) {
    for (int32_t s = 0; s < num_strand_segs; ++s) {
      const int32_t a = strand_segs[size_t(s) * 2 + 0];
      const int32_t b = strand_segs[size_t(s) * 2 + 1];
      if (a < 0 || b < 0 || a >= num_strand_pts || b >= num_strand_pts) continue;
      const float mx = 0.5f * (strand_pos_xyz[a * 3 + 0] + strand_pos_xyz[b * 3 + 0]);
      const float my = 0.5f * (strand_pos_xyz[a * 3 + 1] + strand_pos_xyz[b * 3 + 1]);
      const float mz = 0.5f * (strand_pos_xyz[a * 3 + 2] + strand_pos_xyz[b * 3 + 2]);
      const int32_t ci = floor_clampi((mx - sim->desc.domain_min[0]) * inv_dx, -1, nx);
      const int32_t cj = floor_clampi((my - sim->desc.domain_min[1]) * inv_dx, -1, ny);
      const int32_t ck = floor_clampi((mz - sim->desc.domain_min[2]) * inv_dx, -1, nz);
      if (ci >= 1 && cj >= 1 && ck >= 1 && ci < nx - 1 && cj < ny - 1 && ck < nz - 1) {
        const size_t idx = size_t(ck) * sz + size_t(cj) * sy + size_t(ci);
        if (sim->strand_occ[idx] <= 0.0f) coupled_strand_cells++;
        sim->strand_occ[idx] += 1.0f;
      }
    }
  }

  /* 3. Advance Eulerian airflow (GPU Metal/CUDA/HIP/OneAPI when active, else parallel C++17 CPU).
   * Enforce CFL stability using peak grid, nozzle, wall, and cloth velocity (up to 64 substeps). */
  for (size_t idx = 0; idx < sim->n3; ++idx) {
    const float ux = sim->solid[idx] ? sim->solid_u[idx] : sim->u[idx];
    const float vy = sim->solid[idx] ? sim->solid_v[idx] : sim->v[idx];
    const float wz = sim->solid[idx] ? sim->solid_w[idx] : sim->w[idx];
    const float sp2 = ux * ux + vy * vy + wz * wz;
    if (sp2 > u_peak * u_peak) u_peak = std::sqrt(sp2);
  }
  const float cfl_den = std::max(1e-4f, clampf(sim->desc.cfl_target, 0.25f, 1.5f) * dx);
  const float cfl_ratio = clampf((params->frame_dt * u_peak) / cfl_den, 1.0f, 128.0f);
  const int32_t cfl_subs = int32_t(std::ceil(cfl_ratio));
  const int32_t subs = clampi(std::max(sim->desc.substeps, cfl_subs), 1, 128);
  AngeloAirflowGpuStepArgs gargs{};
  gargs.struct_size = uint32_t(sizeof(AngeloAirflowGpuStepArgs));
  gargs.substeps = subs;
  gargs.pressure_iters = clampi(sim->desc.pressure_iters, 8, 120);
  gargs.use_bfecc = sim->desc.use_bfecc ? 1 : 0;
  gargs.dt = params->frame_dt / float(subs);
  gargs.dx = dx;
  gargs.rho = rho;
  gargs.vorticity = vort;
  gargs.viscosity = sim->desc.viscosity;
  gargs.ambient_wind[0] = amb[0];
  gargs.ambient_wind[1] = amb[1];
  gargs.ambient_wind[2] = amb[2];
  gargs.project_only = 0;

  auto run_fluid_backend = [&](const AngeloAirflowGpuStepArgs &sargs, float &md, float &res) -> int32_t {
    if (sim->gpu_vt && sim->gpu_ctx) {
      int32_t urc = sim->gpu_vt->airflow_upload_state(
          sim->gpu_ctx, sim->u.data(), sim->v.data(), sim->w.data(), sim->p.data(),
          sim->solid.data(), sim->solid_u.data(), sim->solid_v.data(), sim->solid_w.data(),
          sim->face_open_x.data(), sim->face_open_y.data(), sim->face_open_z.data(),
          sim->face_vel_x.data(), sim->face_vel_y.data(), sim->face_vel_z.data(),
          sim->noz_w.data(), sim->noz_u.data(), sim->noz_v.data(), sim->noz_wz.data(),
          int32_t(sim->n3));
      if (urc != 0) return ANGELO_AIRFLOW_ERR_DEVICE_FAIL;
      int32_t src = sim->gpu_vt->airflow_step_fluid(
          sim->gpu_ctx, &sargs, sim->u.data(), sim->v.data(), sim->w.data(), sim->p.data(),
          &md, &res);
      if (src != 0) return ANGELO_AIRFLOW_ERR_DEVICE_FAIL;
      return ANGELO_AIRFLOW_OK;
    }
    cpu_fluid_step(*sim, sargs, md, res);
    return ANGELO_AIRFLOW_OK;
  };

  float max_div = 0.0f;
  float residual = 0.0f;
  int32_t frc = run_fluid_backend(gargs, max_div, residual);
  if (frc != ANGELO_AIRFLOW_OK) return frc;
  if (!std::isfinite(max_div) || !std::isfinite(residual) ||
      !all_finite_buf(sim->u.data(), sim->n3) || !all_finite_buf(sim->v.data(), sim->n3) ||
      !all_finite_buf(sim->w.data(), sim->n3) || !all_finite_buf(sim->p.data(), sim->n3))
  {
    return ANGELO_AIRFLOW_ERR_NONFINITE;
  }

  /* 4. Conservative two-way momentum exchange (cloth triangles + hair segments) with exact
   * staggered-MAC per-axis coordinates, aggregated face mass loading, and physical cell mass. */
  const float dt_frame = params->frame_dt;
  const float max_acc = sim->desc.max_accel_mps2;

  struct OpenStencil {
    size_t cidx[8];
    float w[8];
    int count;
    float sum_w2;
  };
  struct OpenStencil3 {
    OpenStencil ax[3];
    bool any_open() const { return ax[0].count > 0 || ax[1].count > 0 || ax[2].count > 0; }
  };
  /* Exact staggered MAC coordinates: fx=(x-dmin)/dx; u at (fx, fy-0.5, fz-0.5),
   * v at (fx-0.5, fy, fz-0.5), w at (fx-0.5, fy-0.5, fz). */
  auto build_open_stencil3 = [&](float fx, float fy, float fz) -> OpenStencil3 {
    OpenStencil3 st3{};
    const float coords[3][3] = {
        {fx, fy - 0.5f, fz - 0.5f},
        {fx - 0.5f, fy, fz - 0.5f},
        {fx - 0.5f, fy - 0.5f, fz},
    };
    const float *fopens[3] = {
        sim->face_open_x.data(), sim->face_open_y.data(), sim->face_open_z.data(),
    };
    for (int d = 0; d < 3; ++d) {
      const float cx_g = clampf(coords[d][0], 0.0f, float(nx - 1) - 1e-4f);
      const float cy_g = clampf(coords[d][1], 0.0f, float(ny - 1) - 1e-4f);
      const float cz_g = clampf(coords[d][2], 0.0f, float(nz - 1) - 1e-4f);
      const int32_t i0 = int32_t(cx_g), j0 = int32_t(cy_g), k0 = int32_t(cz_g);
      const int32_t i1 = std::min(i0 + 1, nx - 1);
      const int32_t j1 = std::min(j0 + 1, ny - 1);
      const int32_t k1 = std::min(k0 + 1, nz - 1);
      const float tx = cx_g - float(i0), ty = cy_g - float(j0), tz = cz_g - float(k0);
      const int32_t is[2] = {i0, i1}, js[2] = {j0, j1}, ks[2] = {k0, k1};
      const float wx_s[2] = {1.0f - tx, tx}, wy_s[2] = {1.0f - ty, ty}, wz_s[2] = {1.0f - tz, tz};

      OpenStencil &st = st3.ax[d];
      float w_open = 0.0f;
      for (int ck = 0; ck < 2; ++ck) {
        const int32_t kk = ks[ck];
        for (int cj = 0; cj < 2; ++cj) {
          const int32_t jj = js[cj];
          for (int ci = 0; ci < 2; ++ci) {
            const int32_t ii = is[ci];
            const size_t cidx = size_t(kk) * sz + size_t(jj) * sy + size_t(ii);
            if (sim->solid[cidx]) continue;
            if (d == 0 && ii > 0 && sim->solid[cidx - 1]) continue;
            if (d == 1 && jj > 0 && sim->solid[cidx - sy]) continue;
            if (d == 2 && kk > 0 && sim->solid[cidx - sz]) continue;
            /* Exclude completely impermeable (face_open == 0) faces from fluid reaction deposition. */
            const float f_w = fopens[d][cidx];
            if (f_w <= 1e-4f) continue;
            const float wt = wx_s[ci] * wy_s[cj] * wz_s[ck] * f_w;
            if (wt <= 0.0f) continue;
            st.cidx[st.count] = cidx;
            st.w[st.count] = wt;
            st.count++;
            w_open += wt;
          }
        }
      }
      if (w_open <= 1e-6f) {
        /* When an impermeable sheet aligns directly on a MAC face (e.g. z = k*dx, tz = 0),
         * all trilinear weight lands on the blocked face itself. Fall back symmetrically to
         * the immediately adjacent +/-1 open faces along axis d so pressure jump & reaction
         * couple conservatively to both sides of the sheet with zero momentum loss. */
        st.count = 0;
        w_open = 0.0f;
        for (int sgn = -1; sgn <= 1; sgn += 2) {
          const int32_t off_i = (d == 0) ? sgn : 0;
          const int32_t off_j = (d == 1) ? sgn : 0;
          const int32_t off_k = (d == 2) ? sgn : 0;
          for (int ck = 0; ck < 2 && st.count < 8; ++ck) {
            const int32_t kk = ks[ck] + off_k;
            const float wk = (d == 2) ? (ck == 0 ? 1.0f : 0.0f) : wz_s[ck];
            if (wk <= 0.0f || kk < 0 || kk >= nz) continue;
            for (int cj = 0; cj < 2 && st.count < 8; ++cj) {
              const int32_t jj = js[cj] + off_j;
              const float wj = (d == 1) ? (cj == 0 ? 1.0f : 0.0f) : wy_s[cj];
              if (wj <= 0.0f || jj < 0 || jj >= ny) continue;
              for (int ci = 0; ci < 2 && st.count < 8; ++ci) {
                const int32_t ii = is[ci] + off_i;
                const float wi = (d == 0) ? (ci == 0 ? 1.0f : 0.0f) : wx_s[ci];
                if (wi <= 0.0f || ii < 0 || ii >= nx) continue;
                const size_t cidx = size_t(kk) * sz + size_t(jj) * sy + size_t(ii);
                if (sim->solid[cidx]) continue;
                if (d == 0 && ii > 0 && sim->solid[cidx - 1]) continue;
                if (d == 1 && jj > 0 && sim->solid[cidx - sy]) continue;
                if (d == 2 && kk > 0 && sim->solid[cidx - sz]) continue;
                const float f_w = fopens[d][cidx];
                if (f_w <= 1e-4f) continue;
                const float wt = wi * wj * wk * f_w;
                if (wt <= 0.0f) continue;
                st.cidx[st.count] = cidx;
                st.w[st.count] = wt;
                st.count++;
                w_open += wt;
              }
            }
          }
        }
      }
      if (w_open <= 1e-6f) {
        st.count = 0;
        st.sum_w2 = 0.0f;
      }
      else {
        const float inv_w = 1.0f / w_open;
        float sw2 = 0.0f;
        for (int m = 0; m < st.count; ++m) {
          st.w[m] *= inv_w;
          sw2 += st.w[m] * st.w[m];
        }
        st.sum_w2 = sw2;
      }
    }
    return st3;
  };
  auto gather_open_vel = [&](const OpenStencil3 &st3, float out_u[3]) {
    const float *grids[3] = {sim->u.data(), sim->v.data(), sim->w.data()};
    for (int d = 0; d < 3; ++d) {
      float acc = 0.0f;
      const OpenStencil &st = st3.ax[d];
      for (int m = 0; m < st.count; ++m) acc += st.w[m] * grids[d][st.cidx[m]];
      out_u[d] = acc;
    }
  };

  /* Snapshot total open-face fluid momentum BEFORE two-way coupling for physical balance diagnostics. */
  auto sum_open_fluid_momentum = [&]() -> std::array<double, 3> {
    std::array<double, 3> tot = {0.0, 0.0, 0.0};
    for (int32_t k = 0; k < nz; ++k) {
      for (int32_t j = 0; j < ny; ++j) {
        for (int32_t i = 0; i < nx; ++i) {
          const size_t idx = size_t(k) * sz + size_t(j) * sy + size_t(i);
          if (sim->solid[idx]) continue;
          if (i == 0 || !sim->solid[idx - 1]) tot[0] += double(sim->u[idx]) * m_cell_d + sim->rx_rem_u[idx];
          if (j == 0 || !sim->solid[idx - sy]) tot[1] += double(sim->v[idx]) * m_cell_d + sim->rx_rem_v[idx];
          if (k == 0 || !sim->solid[idx - sz]) tot[2] += double(sim->w[idx]) * m_cell_d + sim->rx_rem_w[idx];
        }
      }
    }
    return tot;
  };

  bool any_two_way_deposit = false;
  std::vector<double> rx_u, rx_v, rx_w;
  std::vector<uint8_t> rx_touched;
  std::vector<size_t> rx_cells;
  auto scatter_open_reaction = [&](const OpenStencil3 &st3, const float J_eff[3]) {
    if (!st3.any_open()) return;
    if (rx_u.empty()) {
      rx_u.assign(sim->n3, 0.0);
      rx_v.assign(sim->n3, 0.0);
      rx_w.assign(sim->n3, 0.0);
      rx_touched.assign(sim->n3, 0);
    }
    std::vector<double> *rx_arr[3] = {&rx_u, &rx_v, &rx_w};
    for (int d = 0; d < 3; ++d) {
      const OpenStencil &st = st3.ax[d];
      if (st.count <= 0) continue;
      for (int m = 0; m < st.count; ++m) {
        const size_t cidx = st.cidx[m];
        (*rx_arr[d])[cidx] += -double(J_eff[d]) * double(st.w[m]);
        if (!rx_touched[cidx]) {
          rx_touched[cidx] = 1;
          rx_cells.push_back(cidx);
        }
        any_two_way_deposit = true;
      }
    }
  };

  double mom_struct[3] = {0.0, 0.0, 0.0};
  double mom_pin[3] = {0.0, 0.0, 0.0};

  /* Pre-accumulate per-face stencil multiplicity so dense coincident triangles/strands share m_cell fairly. */
  std::vector<float> face_load_u, face_load_v, face_load_w;
  auto ensure_face_load = [&]() {
    if (face_load_u.empty()) {
      face_load_u.assign(sim->n3, 0.0f);
      face_load_v.assign(sim->n3, 0.0f);
      face_load_w.assign(sim->n3, 0.0f);
    }
  };
  auto add_stencil_load = [&](const OpenStencil3 &st3) {
    ensure_face_load();
    std::vector<float> *fl[3] = {&face_load_u, &face_load_v, &face_load_w};
    for (int d = 0; d < 3; ++d) {
      const OpenStencil &st = st3.ax[d];
      for (int m = 0; m < st.count; ++m) (*fl[d])[st.cidx[m]] += st.w[m];
    }
  };
  auto stencil_inv_mf = [&](const OpenStencil3 &st3, double out_inv_mf[3]) {
    const std::vector<float> *fl[3] = {&face_load_u, &face_load_v, &face_load_w};
    for (int d = 0; d < 3; ++d) {
      const OpenStencil &st = st3.ax[d];
      double acc = 0.0;
      for (int m = 0; m < st.count; ++m) {
        const double load = std::max(1.0, double((*fl[d])[st.cidx[m]]));
        acc += double(st.w[m]) * double(st.w[m]) * load;
      }
      out_inv_mf[d] = acc / m_cell_d;
    }
  };

  /* 4a. Cloth triangle quadrature exchange (semi-implicit drag + physical-Pa normal pressure jump). */
  if (cloth_pos_xyz && cloth_vel_xyz && cloth_tris && num_cloth_tris > 0 && num_cloth_verts > 0) {
    struct TriWork {
      int32_t a, b, c;
      float area;
      float nrm[3];
      float gx, gy, gz;
      OpenStencil3 st;
      float J[3];
    };
    std::vector<TriWork> tri_work;
    tri_work.reserve(size_t(num_cloth_tris));
    std::vector<double> default_cloth_m;
    if (!cloth_vert_mass) default_cloth_m.assign(size_t(num_cloth_verts), 0.0);

    for (int32_t t = 0; t < num_cloth_tris; ++t) {
      const int32_t a = cloth_tris[size_t(t) * 3 + 0];
      const int32_t b = cloth_tris[size_t(t) * 3 + 1];
      const int32_t c = cloth_tris[size_t(t) * 3 + 2];
      if (a < 0 || b < 0 || c < 0 || a >= num_cloth_verts || b >= num_cloth_verts || c >= num_cloth_verts) {
        continue;
      }
      const float *pa = cloth_pos_xyz + size_t(a) * 3;
      const float *pb = cloth_pos_xyz + size_t(b) * 3;
      const float *pc = cloth_pos_xyz + size_t(c) * 3;
      const float e1[3] = {pb[0] - pa[0], pb[1] - pa[1], pb[2] - pa[2]};
      const float e2[3] = {pc[0] - pa[0], pc[1] - pa[1], pc[2] - pa[2]};
      float nrm[3];
      cross3(e1, e2, nrm);
      const float area2 = len3(nrm);
      if (area2 < 1e-10f) continue;
      const float area = 0.5f * area2;
      nrm[0] /= area2; nrm[1] /= area2; nrm[2] /= area2;
      if (!cloth_vert_mass) {
        const double dm = 0.2 * double(area) / 3.0;
        default_cloth_m[size_t(a)] += dm;
        default_cloth_m[size_t(b)] += dm;
        default_cloth_m[size_t(c)] += dm;
      }
      const float cx = (pa[0] + pb[0] + pc[0]) / 3.0f;
      const float cy = (pa[1] + pb[1] + pc[1]) / 3.0f;
      const float cz = (pa[2] + pb[2] + pc[2]) / 3.0f;
      const float fx = (cx - sim->desc.domain_min[0]) * inv_dx;
      const float fy = (cy - sim->desc.domain_min[1]) * inv_dx;
      const float fz = (cz - sim->desc.domain_min[2]) * inv_dx;
      if (fx < 0.0f || fy < 0.0f || fz < 0.0f || fx > float(nx) || fy > float(ny) || fz > float(nz)) {
        continue;
      }
      const OpenStencil3 st = build_open_stencil3(fx, fy, fz);
      if (!st.any_open()) continue;
      add_stencil_load(st);
      tri_work.push_back(TriWork{a, b, c, area, {nrm[0], nrm[1], nrm[2]},
                                 fx - 0.5f, fy - 0.5f, fz - 0.5f, st, {0, 0, 0}});
    }

    std::vector<double> cloth_J(size_t(num_cloth_verts) * 3, 0.0);
    for (TriWork &tw : tri_work) {
      float u_air[3];
      gather_open_vel(tw.st, u_air);
      const float v_s[3] = {
          (cloth_vel_xyz[tw.a * 3 + 0] + cloth_vel_xyz[tw.b * 3 + 0] + cloth_vel_xyz[tw.c * 3 + 0]) / 3.0f,
          (cloth_vel_xyz[tw.a * 3 + 1] + cloth_vel_xyz[tw.b * 3 + 1] + cloth_vel_xyz[tw.c * 3 + 1]) / 3.0f,
          (cloth_vel_xyz[tw.a * 3 + 2] + cloth_vel_xyz[tw.b * 3 + 2] + cloth_vel_xyz[tw.c * 3 + 2]) / 3.0f,
      };
      const float vrel[3] = {
          tw.st.ax[0].count > 0 ? (u_air[0] - v_s[0]) : 0.0f,
          tw.st.ax[1].count > 0 ? (u_air[1] - v_s[1]) : 0.0f,
          tw.st.ax[2].count > 0 ? (u_air[2] - v_s[2]) : 0.0f,
      };
      const float vrel_n = dot3(vrel, tw.nrm);
      const float vrel_t[3] = {
          vrel[0] - vrel_n * tw.nrm[0],
          vrel[1] - vrel_n * tw.nrm[1],
          vrel[2] - vrel_n * tw.nrm[2],
      };
      const float speed_rel = len3(vrel);

      double inv_ms_sum = 0.0;
      const int32_t vs[3] = {tw.a, tw.b, tw.c};
      for (int k = 0; k < 3; ++k) {
        const double mv = cloth_vert_mass ? double(cloth_vert_mass[vs[k]]) : default_cloth_m[size_t(vs[k])];
        if (mv > 0.0) inv_ms_sum += 1.0 / (9.0 * mv);
      }
      double inv_mf_ax[3];
      stencil_inv_mf(tw.st, inv_mf_ax);
      const double inv_mf_n = double(tw.nrm[0] * tw.nrm[0]) * inv_mf_ax[0] +
                              double(tw.nrm[1] * tw.nrm[1]) * inv_mf_ax[1] +
                              double(tw.nrm[2] * tw.nrm[2]) * inv_mf_ax[2];

      const double beta_n = 0.5 * double(rho) * double(tw.area) * double(sim->desc.cloth_drag_coeff) *
                            (0.15 + double(imperm) * 0.85) * (double(speed_rel) + 0.25);
      const double beta_t = 0.12 * double(rho) * double(tw.area) * double(sim->desc.cloth_drag_coeff) *
                            (double(speed_rel) + 0.25);
      const double jn_drag = (double(dt_frame) * beta_n * double(vrel_n)) /
                             (1.0 + double(dt_frame) * beta_n * (inv_mf_n + inv_ms_sum));

      /* Physical gauge pressure jump across the sheet in Pascals (sim->p is already in Pa). */
      const float p_plus = sample_trilinear(sim->p.data(), nx, ny, nz,
                                            tw.gx + tw.nrm[0], tw.gy + tw.nrm[1], tw.gz + tw.nrm[2]);
      const float p_minus = sample_trilinear(sim->p.data(), nx, ny, nz,
                                             tw.gx - tw.nrm[0], tw.gy - tw.nrm[1], tw.gz - tw.nrm[2]);
      const float dp_pa = p_minus - p_plus;
      const float ram_cap = 0.5f * rho * tw.area * (speed_rel * speed_rel + 0.5f) * dt_frame;
      const float jn_press = clampf(dt_frame * tw.area * imperm * dp_pa, -ram_cap, ram_cap);

      for (int d = 0; d < 3; ++d) {
        if (tw.st.ax[d].count <= 0) {
          tw.J[d] = 0.0f;
        }
        else {
          const double denom_td = 1.0 + double(dt_frame) * beta_t * (inv_mf_ax[d] + inv_ms_sum);
          tw.J[d] = float((jn_drag + double(jn_press)) * double(tw.nrm[d]) +
                          (double(dt_frame) * beta_t * double(vrel_t[d])) / denom_td);
        }
      }
      if (!is_finite3(tw.J)) {
        tw.J[0] = tw.J[1] = tw.J[2] = 0.0f;
        continue;
      }
      for (int d = 0; d < 3; ++d) {
        cloth_J[size_t(tw.a) * 3 + d] += double(tw.J[d]) / 3.0;
        cloth_J[size_t(tw.b) * 3 + d] += double(tw.J[d]) / 3.0;
        cloth_J[size_t(tw.c) * 3 + d] += double(tw.J[d]) / 3.0;
      }
    }

    std::vector<float> cloth_scale(size_t(num_cloth_verts), 1.0f);
    for (int32_t vi = 0; vi < num_cloth_verts; ++vi) {
      const double mv = cloth_vert_mass ? double(cloth_vert_mass[vi]) : default_cloth_m[size_t(vi)];
      if (mv <= 0.0) {
        cloth_scale[size_t(vi)] = 1.0f;
        for (int d = 0; d < 3; ++d) mom_pin[d] += cloth_J[size_t(vi) * 3 + d];
        continue;
      }
      const double inv_m_dt = 1.0 / (mv * double(dt_frame));
      double acc_d[3] = {
          cloth_J[size_t(vi) * 3 + 0] * inv_m_dt,
          cloth_J[size_t(vi) * 3 + 1] * inv_m_dt,
          cloth_J[size_t(vi) * 3 + 2] * inv_m_dt,
      };
      const double amag = std::sqrt(acc_d[0] * acc_d[0] + acc_d[1] * acc_d[1] + acc_d[2] * acc_d[2]);
      double sc = 1.0;
      if (amag > double(max_acc)) {
        sc = double(max_acc) / amag;
        acc_d[0] *= sc; acc_d[1] *= sc; acc_d[2] *= sc;
      }
      cloth_scale[size_t(vi)] = float(sc);
      if (out_cloth_pull_mps2) {
        out_cloth_pull_mps2[size_t(vi) * 3 + 0] = float(acc_d[0]);
        out_cloth_pull_mps2[size_t(vi) * 3 + 1] = float(acc_d[1]);
        out_cloth_pull_mps2[size_t(vi) * 3 + 2] = float(acc_d[2]);
      }
      const double m_dt = mv * double(dt_frame);
      mom_struct[0] += m_dt * acc_d[0];
      mom_struct[1] += m_dt * acc_d[1];
      mom_struct[2] += m_dt * acc_d[2];
    }

    if (two_way) {
      for (const TriWork &tw : tri_work) {
        const float s_avg = (cloth_scale[size_t(tw.a)] + cloth_scale[size_t(tw.b)] + cloth_scale[size_t(tw.c)]) / 3.0f;
        const float J_eff[3] = {tw.J[0] * s_avg, tw.J[1] * s_avg, tw.J[2] * s_avg};
        scatter_open_reaction(tw.st, J_eff);
      }
    }
  }

  /* 4b. Hair strand segment exchange (anisotropic cylinder drag + density sheltering). */
  if (strand_pos_xyz && strand_vel_xyz && strand_segs && num_strand_segs > 0 && num_strand_pts > 0) {
    if (out_strand_breeze_mps) {
      for (int32_t pi = 0; pi < num_strand_pts; ++pi) {
        const float fx = (strand_pos_xyz[pi * 3 + 0] - sim->desc.domain_min[0]) * inv_dx;
        const float fy = (strand_pos_xyz[pi * 3 + 1] - sim->desc.domain_min[1]) * inv_dx;
        const float fz = (strand_pos_xyz[pi * 3 + 2] - sim->desc.domain_min[2]) * inv_dx;
        if (fx >= 0.0f && fy >= 0.0f && fz >= 0.0f && fx <= float(nx) && fy <= float(ny) && fz <= float(nz)) {
          float sv[3];
          sample_mac_vel_cpu(sim->u.data(), sim->v.data(), sim->w.data(), nx, ny, nz, fx, fy, fz, sv);
          out_strand_breeze_mps[pi * 3 + 0] = sv[0];
          out_strand_breeze_mps[pi * 3 + 1] = sv[1];
          out_strand_breeze_mps[pi * 3 + 2] = sv[2];
        }
        else {
          out_strand_breeze_mps[pi * 3 + 0] = amb[0];
          out_strand_breeze_mps[pi * 3 + 1] = amb[1];
          out_strand_breeze_mps[pi * 3 + 2] = amb[2];
        }
      }
    }

    struct SegWork {
      int32_t a, b;
      float slen;
      float tang[3];
      float fx, fy, fz;
      double diam;
      OpenStencil3 st;
      float J[3];
    };
    std::vector<SegWork> seg_work;
    seg_work.reserve(size_t(num_strand_segs));
    std::vector<double> default_strand_m;
    if (!strand_vert_mass) default_strand_m.assign(size_t(num_strand_pts), 0.0);

    for (int32_t s = 0; s < num_strand_segs; ++s) {
      const int32_t a = strand_segs[size_t(s) * 2 + 0];
      const int32_t b = strand_segs[size_t(s) * 2 + 1];
      if (a < 0 || b < 0 || a >= num_strand_pts || b >= num_strand_pts) continue;
      const float *pa = strand_pos_xyz + size_t(a) * 3;
      const float *pb = strand_pos_xyz + size_t(b) * 3;
      const float seg[3] = {pb[0] - pa[0], pb[1] - pa[1], pb[2] - pa[2]};
      const float slen = len3(seg);
      if (slen < 1e-7f) continue;
      const double diam = strand_diam_m ? std::max(1e-9, 0.5 * (double(strand_diam_m[a]) + double(strand_diam_m[b]))) : 7.4e-5;
      if (!strand_vert_mass) {
        const double dm = 0.5 * 1300.0 * 0.25 * 3.141592653589793 * diam * diam * double(slen);
        default_strand_m[size_t(a)] += dm;
        default_strand_m[size_t(b)] += dm;
      }
      const float mx = 0.5f * (pa[0] + pb[0]);
      const float my = 0.5f * (pa[1] + pb[1]);
      const float mz = 0.5f * (pa[2] + pb[2]);
      const float fx = (mx - sim->desc.domain_min[0]) * inv_dx;
      const float fy = (my - sim->desc.domain_min[1]) * inv_dx;
      const float fz = (mz - sim->desc.domain_min[2]) * inv_dx;
      if (fx < 0.0f || fy < 0.0f || fz < 0.0f || fx > float(nx) || fy > float(ny) || fz > float(nz)) {
        continue;
      }
      const OpenStencil3 st = build_open_stencil3(fx, fy, fz);
      if (!st.any_open()) continue;
      add_stencil_load(st);
      seg_work.push_back(SegWork{a, b, slen, {seg[0] / slen, seg[1] / slen, seg[2] / slen},
                                 fx, fy, fz, diam, st, {0, 0, 0}});
    }

    std::vector<double> strand_J(size_t(num_strand_pts) * 3, 0.0);
    for (SegWork &sw : seg_work) {
      const int32_t ci = clampi(int32_t(std::floor(sw.fx)), 0, nx - 1);
      const int32_t cj = clampi(int32_t(std::floor(sw.fy)), 0, ny - 1);
      const int32_t ck = clampi(int32_t(std::floor(sw.fz)), 0, nz - 1);
      const float occ = sim->strand_occ[size_t(ck) * sz + size_t(cj) * sy + size_t(ci)];
      const float shelter = 1.0f / (1.0f + sim->desc.hair_sheltering * std::max(0.0f, occ - 1.0f) * 0.25f);

      float u_air[3];
      gather_open_vel(sw.st, u_air);
      const float v_s[3] = {
          0.5f * (strand_vel_xyz[sw.a * 3 + 0] + strand_vel_xyz[sw.b * 3 + 0]),
          0.5f * (strand_vel_xyz[sw.a * 3 + 1] + strand_vel_xyz[sw.b * 3 + 1]),
          0.5f * (strand_vel_xyz[sw.a * 3 + 2] + strand_vel_xyz[sw.b * 3 + 2]),
      };
      const float vrel[3] = {
          sw.st.ax[0].count > 0 ? (u_air[0] - v_s[0]) : 0.0f,
          sw.st.ax[1].count > 0 ? (u_air[1] - v_s[1]) : 0.0f,
          sw.st.ax[2].count > 0 ? (u_air[2] - v_s[2]) : 0.0f,
      };
      const float v_par = dot3(vrel, sw.tang);
      const float v_perp[3] = {
          vrel[0] - v_par * sw.tang[0],
          vrel[1] - v_par * sw.tang[1],
          vrel[2] - v_par * sw.tang[2],
      };
      const double proj_area = double(sw.slen) * sw.diam * double(shelter);
      const double speed_rel = double(len3(vrel));
      const double beta_perp = 0.5 * double(rho) * proj_area * double(sim->desc.hair_drag_coeff) * (speed_rel + 0.3);
      const double beta_par = 0.15 * beta_perp;

      double inv_ms = 0.0;
      const double ma = strand_vert_mass ? double(strand_vert_mass[sw.a]) : default_strand_m[size_t(sw.a)];
      const double mb = strand_vert_mass ? double(strand_vert_mass[sw.b]) : default_strand_m[size_t(sw.b)];
      if (ma > 0.0) inv_ms += 0.25 / ma;
      if (mb > 0.0) inv_ms += 0.25 / mb;

      double inv_mf_ax[3];
      stencil_inv_mf(sw.st, inv_mf_ax);
      const double inv_mf_par = double(sw.tang[0] * sw.tang[0]) * inv_mf_ax[0] +
                                double(sw.tang[1] * sw.tang[1]) * inv_mf_ax[1] +
                                double(sw.tang[2] * sw.tang[2]) * inv_mf_ax[2];
      const double j_par = (double(dt_frame) * beta_par * double(v_par)) /
                           (1.0 + double(dt_frame) * beta_par * (inv_mf_par + inv_ms));
      for (int d = 0; d < 3; ++d) {
        if (sw.st.ax[d].count <= 0) {
          sw.J[d] = 0.0f;
        }
        else {
          const double d_perp_d = 1.0 + double(dt_frame) * beta_perp * (inv_mf_ax[d] + inv_ms);
          sw.J[d] = float(j_par * double(sw.tang[d]) + (double(dt_frame) * beta_perp * double(v_perp[d])) / d_perp_d);
        }
      }
      if (!is_finite3(sw.J)) {
        sw.J[0] = sw.J[1] = sw.J[2] = 0.0f;
        continue;
      }
      for (int d = 0; d < 3; ++d) {
        strand_J[size_t(sw.a) * 3 + d] += 0.5 * double(sw.J[d]);
        strand_J[size_t(sw.b) * 3 + d] += 0.5 * double(sw.J[d]);
      }
    }

    std::vector<float> strand_scale(size_t(num_strand_pts), 1.0f);
    for (int32_t pi = 0; pi < num_strand_pts; ++pi) {
      const double mp = strand_vert_mass ? double(strand_vert_mass[pi]) : default_strand_m[size_t(pi)];
      if (mp <= 0.0) {
        strand_scale[size_t(pi)] = 1.0f;
        for (int d = 0; d < 3; ++d) mom_pin[d] += strand_J[size_t(pi) * 3 + d];
        continue;
      }
      const double inv_m_dt = 1.0 / (mp * double(dt_frame));
      double acc_d[3] = {
          strand_J[size_t(pi) * 3 + 0] * inv_m_dt,
          strand_J[size_t(pi) * 3 + 1] * inv_m_dt,
          strand_J[size_t(pi) * 3 + 2] * inv_m_dt,
      };
      const double amag = std::sqrt(acc_d[0] * acc_d[0] + acc_d[1] * acc_d[1] + acc_d[2] * acc_d[2]);
      double sc = 1.0;
      if (amag > double(max_acc)) {
        sc = double(max_acc) / amag;
        acc_d[0] *= sc; acc_d[1] *= sc; acc_d[2] *= sc;
      }
      strand_scale[size_t(pi)] = float(sc);
      if (out_strand_pull_mps2) {
        out_strand_pull_mps2[size_t(pi) * 3 + 0] = float(acc_d[0]);
        out_strand_pull_mps2[size_t(pi) * 3 + 1] = float(acc_d[1]);
        out_strand_pull_mps2[size_t(pi) * 3 + 2] = float(acc_d[2]);
      }
      const double m_dt = mp * double(dt_frame);
      mom_struct[0] += m_dt * acc_d[0];
      mom_struct[1] += m_dt * acc_d[1];
      mom_struct[2] += m_dt * acc_d[2];
    }

    if (two_way) {
      for (const SegWork &sc_e : seg_work) {
        const float s_avg = 0.5f * (strand_scale[size_t(sc_e.a)] + strand_scale[size_t(sc_e.b)]);
        const float J_eff[3] = {sc_e.J[0] * s_avg, sc_e.J[1] * s_avg, sc_e.J[2] * s_avg};
        scatter_open_reaction(sc_e.st, J_eff);
      }
    }
  }

  /* Measure open-face fluid momentum BEFORE deposit and commit impulses with exact double residuals. */
  const std::array<double, 3> mom_fluid_before = two_way ? sum_open_fluid_momentum() : std::array<double, 3>{0.0, 0.0, 0.0};
  double mom_fluid_deposit[3] = {0.0, 0.0, 0.0};
  bool any_grid_delta = false;
  if (any_two_way_deposit && !rx_cells.empty()) {
    const double inv_m_d = 1.0 / m_cell_d;
    for (size_t cidx : rx_cells) {
      const int32_t ck = int32_t(cidx / sz);
      const size_t rem = cidx - size_t(ck) * sz;
      const int32_t cj = int32_t(rem / sy);
      const int32_t ci = int32_t(rem - size_t(cj) * sy);
      const bool open_u = !sim->solid[cidx] && (ci == 0 || !sim->solid[cidx - 1]) && sim->face_open_x[cidx] > 1e-4f;
      const bool open_v = !sim->solid[cidx] && (cj == 0 || !sim->solid[cidx - sy]) && sim->face_open_y[cidx] > 1e-4f;
      const bool open_w = !sim->solid[cidx] && (ck == 0 || !sim->solid[cidx - sz]) && sim->face_open_z[cidx] > 1e-4f;
      if (open_u) {
        const float uf0 = sim->u[cidx];
        const double u0 = double(uf0), prev_ru = sim->rx_rem_u[cidx];
        const double req_u = prev_ru + rx_u[cidx];
        sim->u[cidx] = float(u0 + req_u * inv_m_d);
        if (sim->u[cidx] != uf0) any_grid_delta = true;
        const double du_p = (double(sim->u[cidx]) - u0) * m_cell_d;
        sim->rx_rem_u[cidx] = req_u - du_p;
        mom_fluid_deposit[0] += du_p + (sim->rx_rem_u[cidx] - prev_ru);
      }
      else {
        sim->rx_rem_u[cidx] = 0.0;
      }
      if (open_v) {
        const float vf0 = sim->v[cidx];
        const double v0 = double(vf0), prev_rv = sim->rx_rem_v[cidx];
        const double req_v = prev_rv + rx_v[cidx];
        sim->v[cidx] = float(v0 + req_v * inv_m_d);
        if (sim->v[cidx] != vf0) any_grid_delta = true;
        const double dv_p = (double(sim->v[cidx]) - v0) * m_cell_d;
        sim->rx_rem_v[cidx] = req_v - dv_p;
        mom_fluid_deposit[1] += dv_p + (sim->rx_rem_v[cidx] - prev_rv);
      }
      else {
        sim->rx_rem_v[cidx] = 0.0;
      }
      if (open_w) {
        const float wf0 = sim->w[cidx];
        const double w0 = double(wf0), prev_rw = sim->rx_rem_w[cidx];
        const double req_w = prev_rw + rx_w[cidx];
        sim->w[cidx] = float(w0 + req_w * inv_m_d);
        if (sim->w[cidx] != wf0) any_grid_delta = true;
        const double dw_p = (double(sim->w[cidx]) - w0) * m_cell_d;
        sim->rx_rem_w[cidx] = req_w - dw_p;
        mom_fluid_deposit[2] += dw_p + (sim->rx_rem_w[cidx] - prev_rw);
      }
      else {
        sim->rx_rem_w[cidx] = 0.0;
      }
    }
  }

  /* 4c. Post-coupling physical-Pa Helmholtz-Hodge projection preserving worst diagnostics. */
  if (two_way && any_grid_delta) {
    std::vector<float> p_prev = sim->p;
    std::fill(sim->p.begin(), sim->p.end(), 0.0f);
    AngeloAirflowGpuStepArgs pargs = gargs;
    pargs.substeps = 1;
    pargs.dt = dt_frame;
    pargs.project_only = 1;
    float md2 = 0.0f, res2 = 0.0f;
    int32_t prc = run_fluid_backend(pargs, md2, res2);
    if (prc != ANGELO_AIRFLOW_OK) return prc;
    max_div = std::max(max_div, md2);
    residual = std::max(residual, res2);
    for (size_t idx = 0; idx < sim->n3; ++idx) {
      sim->p[idx] += p_prev[idx];
    }
  }

  /* Independent fluid momentum delta measurement across the full grid (physical momentum audit). */
  const std::array<double, 3> mom_fluid_after = two_way ? sum_open_fluid_momentum() : std::array<double, 3>{0.0, 0.0, 0.0};
  const double mom_fluid_actual[3] = {
      mom_fluid_after[0] - mom_fluid_before[0],
      mom_fluid_after[1] - mom_fluid_before[1],
      mom_fluid_after[2] - mom_fluid_before[2],
  };

  /* 5. Gather final telemetry and verify finiteness of BOTH velocities AND pressure. */
  int32_t active_cells = 0, solid_cells = 0;
  float max_spd = 0.0f;
  double sum_spd = 0.0;
  bool all_finite = true;
  for (size_t idx = 0; idx < sim->n3; ++idx) {
    if (!std::isfinite(sim->p[idx])) {
      all_finite = false;
      break;
    }
    if (sim->solid[idx]) {
      solid_cells++;
      continue;
    }
    const float ux = sim->u[idx], vy = sim->v[idx], wz = sim->w[idx];
    if (!std::isfinite(ux) || !std::isfinite(vy) || !std::isfinite(wz)) {
      all_finite = false;
      break;
    }
    const float sp = std::sqrt(ux * ux + vy * vy + wz * wz);
    if (sp > max_spd) max_spd = sp;
    sum_spd += double(sp);
    active_cells++;
  }
  if (!all_finite) return ANGELO_AIRFLOW_ERR_NONFINITE;

  if (out_stats) {
    std::memset(out_stats, 0, sizeof(*out_stats));
    out_stats->struct_size = uint32_t(sizeof(*out_stats));
    out_stats->backend_used = sim->backend_used;
    out_stats->active_cells = active_cells;
    out_stats->solid_cells = solid_cells;
    out_stats->nozzle_cells = nozzle_cells;
    out_stats->coupled_cloth_cells = coupled_cloth_cells;
    out_stats->coupled_strand_cells = coupled_strand_cells;
    out_stats->substeps_run = subs;
    out_stats->max_speed_mps = max_spd;
    out_stats->mean_speed_mps = active_cells > 0 ? float(sum_spd / double(active_cells)) : 0.0f;
    out_stats->max_div = max_div;
    out_stats->pressure_residual = residual;
    const double mom_tot[3] = {
        mom_struct[0] + mom_pin[0],
        mom_struct[1] + mom_pin[1],
        mom_struct[2] + mom_pin[2],
    };
    const double t_mag = std::sqrt(mom_tot[0] * mom_tot[0] + mom_tot[1] * mom_tot[1] + mom_tot[2] * mom_tot[2]);
    const double f_mag = std::sqrt(mom_fluid_deposit[0] * mom_fluid_deposit[0] +
                                   mom_fluid_deposit[1] * mom_fluid_deposit[1] +
                                   mom_fluid_deposit[2] * mom_fluid_deposit[2]);
    const double imb = std::sqrt(
        (mom_fluid_deposit[0] + mom_tot[0]) * (mom_fluid_deposit[0] + mom_tot[0]) +
        (mom_fluid_deposit[1] + mom_tot[1]) * (mom_fluid_deposit[1] + mom_tot[1]) +
        (mom_fluid_deposit[2] + mom_tot[2]) * (mom_fluid_deposit[2] + mom_tot[2]));
    const double peak_m = std::max(t_mag, f_mag);
    const double imb_rel = (two_way && peak_m > 0.0) ? (imb / peak_m) : 0.0;
    out_stats->impulse_balance_rel = float(imb_rel);
    const bool proj_ok = std::isfinite(residual) && std::isfinite(max_div) && (residual < 0.25f || max_div <= 1e-4f);
    out_stats->converged = (all_finite && proj_ok && (!two_way || imb_rel <= 1e-4)) ? 1 : 0;
    for (int d = 0; d < 3; ++d) {
      out_stats->momentum_fluid_delta[d] = float(mom_fluid_actual[d]);
      out_stats->momentum_struct_delta[d] = float(mom_struct[d]);
    }
    const auto t_end = std::chrono::steady_clock::now();
    out_stats->sim_ms = std::chrono::duration<float, std::milli>(t_end - t_start).count();
  }
  return ANGELO_AIRFLOW_OK;
  }
  catch (...) {
    return ANGELO_AIRFLOW_ERR_DEVICE_FAIL;
  }
}

ANGELO_GPUSIM_API int32_t angelo_airflow_read_field(AngeloAirflowSim *sim,
                                                    float *out_vel_xyz,
                                                    float *out_pressure,
                                                    uint8_t *out_solid_mask)
{
  if (!sim) return ANGELO_AIRFLOW_ERR_INVALID_ARG;
  const int32_t nx = sim->desc.nx, ny = sim->desc.ny, nz = sim->desc.nz;
  const size_t sy = size_t(nx), sz = size_t(nx) * size_t(ny);
  if (out_vel_xyz) {
    /* Reconstruct exact cell-centered velocity vectors by averaging bracketing MAC faces. */
    for (int32_t k = 0; k < nz; ++k) {
      const size_t k_hi = size_t(std::min(k + 1, nz - 1)) * sz;
      for (int32_t j = 0; j < ny; ++j) {
        const size_t j_hi = size_t(std::min(j + 1, ny - 1)) * sy;
        for (int32_t i = 0; i < nx; ++i) {
          const size_t idx = size_t(k) * sz + size_t(j) * sy + size_t(i);
          const size_t i_hi = size_t(std::min(i + 1, nx - 1));
          out_vel_xyz[idx * 3 + 0] = 0.5f * (sim->u[idx] + sim->u[size_t(k) * sz + size_t(j) * sy + i_hi]);
          out_vel_xyz[idx * 3 + 1] = 0.5f * (sim->v[idx] + sim->v[size_t(k) * sz + j_hi + size_t(i)]);
          out_vel_xyz[idx * 3 + 2] = 0.5f * (sim->w[idx] + sim->w[k_hi + size_t(j) * sy + size_t(i)]);
        }
      }
    }
  }
  if (out_pressure) {
    std::memcpy(out_pressure, sim->p.data(), sim->n3 * sizeof(float));
  }
  if (out_solid_mask) {
    std::memcpy(out_solid_mask, sim->solid.data(), sim->n3);
  }
  return ANGELO_AIRFLOW_OK;
}

ANGELO_GPUSIM_API int32_t angelo_airflow_sample_points(AngeloAirflowSim *sim,
                                                       const float *pts_xyz,
                                                       int32_t count,
                                                       float *out_vel_xyz,
                                                       float *out_pressure)
{
  if (!sim || !pts_xyz || count < 0) return ANGELO_AIRFLOW_ERR_INVALID_ARG;
  const int32_t nx = sim->desc.nx, ny = sim->desc.ny, nz = sim->desc.nz;
  const float inv_dx = 1.0f / sim->desc.dx;
  for (int32_t p = 0; p < count; ++p) {
    const float fx = (pts_xyz[p * 3 + 0] - sim->desc.domain_min[0]) * inv_dx;
    const float fy = (pts_xyz[p * 3 + 1] - sim->desc.domain_min[1]) * inv_dx;
    const float fz = (pts_xyz[p * 3 + 2] - sim->desc.domain_min[2]) * inv_dx;
    const bool inside = (fx >= 0.0f && fy >= 0.0f && fz >= 0.0f &&
                         fx <= float(nx) && fy <= float(ny) && fz <= float(nz));
    if (out_vel_xyz) {
      if (inside) {
        float sv[3];
        sample_mac_vel_cpu(sim->u.data(), sim->v.data(), sim->w.data(), nx, ny, nz, fx, fy, fz, sv);
        out_vel_xyz[p * 3 + 0] = sv[0];
        out_vel_xyz[p * 3 + 1] = sv[1];
        out_vel_xyz[p * 3 + 2] = sv[2];
      }
      else {
        out_vel_xyz[p * 3 + 0] = sim->desc.ambient_wind[0];
        out_vel_xyz[p * 3 + 1] = sim->desc.ambient_wind[1];
        out_vel_xyz[p * 3 + 2] = sim->desc.ambient_wind[2];
      }
    }
    if (out_pressure) {
      out_pressure[p] = inside ? sample_trilinear(sim->p.data(), nx, ny, nz, fx - 0.5f, fy - 0.5f, fz - 0.5f) : 0.0f;
    }
  }
  return ANGELO_AIRFLOW_OK;
}

ANGELO_GPUSIM_API int32_t angelo_airflow_trace_streamlines(AngeloAirflowSim *sim,
                                                           const float *seeds_xyz,
                                                           int32_t num_seeds,
                                                           int32_t max_steps,
                                                           float step_m,
                                                           float *out_pts_xyz,
                                                           float *out_speeds_mps,
                                                           int32_t *out_counts)
{
  if (!sim || !seeds_xyz || !out_pts_xyz || !out_speeds_mps || !out_counts ||
      num_seeds <= 0 || max_steps < 2 || !(step_m > 1e-5f) || !std::isfinite(step_m))
  {
    return ANGELO_AIRFLOW_ERR_INVALID_ARG;
  }
  try {
  const int32_t nx = sim->desc.nx, ny = sim->desc.ny, nz = sim->desc.nz;
  const size_t sy = size_t(nx), sz = size_t(nx) * size_t(ny);
  const float dx = sim->desc.dx, inv_dx = 1.0f / dx;
  const float dmin[3] = {sim->desc.domain_min[0], sim->desc.domain_min[1], sim->desc.domain_min[2]};
  const float dmax[3] = {dmin[0] + float(nx) * dx, dmin[1] + float(ny) * dx, dmin[2] + float(nz) * dx};

  auto sample_vel = [&](const float pt[3], float vel[3]) -> bool {
    if (!is_finite3(pt) ||
        pt[0] < dmin[0] || pt[1] < dmin[1] || pt[2] < dmin[2] ||
        pt[0] > dmax[0] || pt[1] > dmax[1] || pt[2] > dmax[2])
    {
      return false;
    }
    const float fx = (pt[0] - dmin[0]) * inv_dx;
    const float fy = (pt[1] - dmin[1]) * inv_dx;
    const float fz = (pt[2] - dmin[2]) * inv_dx;
    const int32_t ci = clampi(int32_t(std::floor(fx)), 0, nx - 1);
    const int32_t cj = clampi(int32_t(std::floor(fy)), 0, ny - 1);
    const int32_t ck = clampi(int32_t(std::floor(fz)), 0, nz - 1);
    if (sim->solid[size_t(ck) * sz + size_t(cj) * sy + size_t(ci)]) return false;
    sample_mac_vel_cpu(sim->u.data(), sim->v.data(), sim->w.data(), nx, ny, nz, fx, fy, fz, vel);
    return true;
  };

  for (int32_t si = 0; si < num_seeds; ++si) {
    float cur[3] = {seeds_xyz[si * 3 + 0], seeds_xyz[si * 3 + 1], seeds_xyz[si * 3 + 2]};
    float v0[3];
    if (!sample_vel(cur, v0)) {
      out_counts[si] = 0;
      continue;
    }
    const int32_t half_b = max_steps / 3;
    std::vector<float> back_pts;
    std::vector<float> back_spds;
    float p_b[3] = {cur[0], cur[1], cur[2]};
    for (int32_t st = 0; st < half_b; ++st) {
      float vb[3], vm[3];
      if (!sample_vel(p_b, vb)) break;
      const float sp = len3(vb);
      if (sp < 1e-3f) break;
      const float h = step_m / sp;
      float mid[3] = {p_b[0] - 0.5f * h * vb[0], p_b[1] - 0.5f * h * vb[1], p_b[2] - 0.5f * h * vb[2]};
      if (!sample_vel(mid, vm)) break;
      const float spm = len3(vm);
      if (spm < 1e-3f) break;
      const float hm = step_m / spm;
      p_b[0] -= hm * vm[0]; p_b[1] -= hm * vm[1]; p_b[2] -= hm * vm[2];
      float vchk[3];
      if (!sample_vel(p_b, vchk)) break;
      back_pts.push_back(p_b[0]); back_pts.push_back(p_b[1]); back_pts.push_back(p_b[2]);
      back_spds.push_back(len3(vchk));
    }

    int32_t cnt = 0;
    const size_t base = size_t(si) * size_t(max_steps);
    for (int32_t bi = int32_t(back_spds.size()) - 1; bi >= 0 && cnt < max_steps; --bi) {
      out_pts_xyz[(base + size_t(cnt)) * 3 + 0] = back_pts[size_t(bi) * 3 + 0];
      out_pts_xyz[(base + size_t(cnt)) * 3 + 1] = back_pts[size_t(bi) * 3 + 1];
      out_pts_xyz[(base + size_t(cnt)) * 3 + 2] = back_pts[size_t(bi) * 3 + 2];
      out_speeds_mps[base + size_t(cnt)] = back_spds[size_t(bi)];
      cnt++;
    }
    if (cnt < max_steps) {
      out_pts_xyz[(base + size_t(cnt)) * 3 + 0] = cur[0];
      out_pts_xyz[(base + size_t(cnt)) * 3 + 1] = cur[1];
      out_pts_xyz[(base + size_t(cnt)) * 3 + 2] = cur[2];
      out_speeds_mps[base + size_t(cnt)] = len3(v0);
      cnt++;
    }
    float p_f[3] = {cur[0], cur[1], cur[2]};
    while (cnt < max_steps) {
      float vf[3], vm[3];
      if (!sample_vel(p_f, vf)) break;
      const float sp = len3(vf);
      if (sp < 1e-3f) break;
      const float h = step_m / sp;
      float mid[3] = {p_f[0] + 0.5f * h * vf[0], p_f[1] + 0.5f * h * vf[1], p_f[2] + 0.5f * h * vf[2]};
      if (!sample_vel(mid, vm)) break;
      const float spm = len3(vm);
      if (spm < 1e-3f) break;
      const float hm = step_m / spm;
      p_f[0] += hm * vm[0]; p_f[1] += hm * vm[1]; p_f[2] += hm * vm[2];
      float vchk[3];
      if (!sample_vel(p_f, vchk)) break;
      out_pts_xyz[(base + size_t(cnt)) * 3 + 0] = p_f[0];
      out_pts_xyz[(base + size_t(cnt)) * 3 + 1] = p_f[1];
      out_pts_xyz[(base + size_t(cnt)) * 3 + 2] = p_f[2];
      out_speeds_mps[base + size_t(cnt)] = len3(vchk);
      cnt++;
    }
    out_counts[si] = cnt;
  }
  return ANGELO_AIRFLOW_OK;
  }
  catch (...) {
    return ANGELO_AIRFLOW_ERR_DEVICE_FAIL;
  }
}

ANGELO_GPUSIM_API int32_t angelo_airflow_advect_tracers(AngeloAirflowSim *sim,
                                                        float *inout_pts_xyz,
                                                        float *out_speeds_mps,
                                                        int32_t num_tracers,
                                                        float dt)
{
  if (!sim || !inout_pts_xyz || num_tracers < 0 || !std::isfinite(dt)) {
    return ANGELO_AIRFLOW_ERR_INVALID_ARG;
  }
  const int32_t nx = sim->desc.nx, ny = sim->desc.ny, nz = sim->desc.nz;
  const size_t sy = size_t(nx), sz = size_t(nx) * size_t(ny);
  const float dx = sim->desc.dx, inv_dx = 1.0f / dx;
  const float dmin[3] = {sim->desc.domain_min[0], sim->desc.domain_min[1], sim->desc.domain_min[2]};

  auto cell_blocked = [&](const float q[3]) -> bool {
    const int32_t ci = floor_clampi((q[0] - dmin[0]) * inv_dx, 0, nx - 1);
    const int32_t cj = floor_clampi((q[1] - dmin[1]) * inv_dx, 0, ny - 1);
    const int32_t ck = floor_clampi((q[2] - dmin[2]) * inv_dx, 0, nz - 1);
    return sim->solid[size_t(ck) * sz + size_t(cj) * sy + size_t(ci)] != 0;
  };
  /* Exact 3D Amanatides-Woo DDA voxel & MAC-face traversal (never skips diagonal solid corners). */
  auto face_blocked_transition = [&](const float prev[3], const float cand[3]) -> bool {
    if (!is_finite3(prev) || !is_finite3(cand)) return true;
    const double gx0 = double(prev[0] - dmin[0]) * double(inv_dx);
    const double gy0 = double(prev[1] - dmin[1]) * double(inv_dx);
    const double gz0 = double(prev[2] - dmin[2]) * double(inv_dx);
    const double gx1 = double(cand[0] - dmin[0]) * double(inv_dx);
    const double gy1 = double(cand[1] - dmin[1]) * double(inv_dx);
    const double gz1 = double(cand[2] - dmin[2]) * double(inv_dx);
    int32_t ci = floor_clampi(float(gx0), 0, nx - 1);
    int32_t cj = floor_clampi(float(gy0), 0, ny - 1);
    int32_t ck = floor_clampi(float(gz0), 0, nz - 1);
    const int32_t ti = floor_clampi(float(gx1), 0, nx - 1);
    const int32_t tj = floor_clampi(float(gy1), 0, ny - 1);
    const int32_t tk = floor_clampi(float(gz1), 0, nz - 1);
    if (sim->solid[size_t(ck) * sz + size_t(cj) * sy + size_t(ci)]) return true;
    if (ci == ti && cj == tj && ck == tk) return false;
    const double dx_g = gx1 - gx0, dy_g = gy1 - gy0, dz_g = gz1 - gz0;
    const int32_t sx = (dx_g > 0.0) ? 1 : (dx_g < 0.0 ? -1 : 0);
    const int32_t sy_d = (dy_g > 0.0) ? 1 : (dy_g < 0.0 ? -1 : 0);
    const int32_t sz_d = (dz_g > 0.0) ? 1 : (dz_g < 0.0 ? -1 : 0);
    double tmx = (sx != 0) ? ((double(ci + (sx > 0 ? 1 : 0)) - gx0) / dx_g) : 1e30;
    double tmy = (sy_d != 0) ? ((double(cj + (sy_d > 0 ? 1 : 0)) - gy0) / dy_g) : 1e30;
    double tmz = (sz_d != 0) ? ((double(ck + (sz_d > 0 ? 1 : 0)) - gz0) / dz_g) : 1e30;
    const double tdx = (sx != 0) ? std::abs(1.0 / dx_g) : 1e30;
    const double tdy = (sy_d != 0) ? std::abs(1.0 / dy_g) : 1e30;
    const double tdz = (sz_d != 0) ? std::abs(1.0 / dz_g) : 1e30;
    const int32_t max_steps = std::abs(ti - ci) + std::abs(tj - cj) + std::abs(tk - ck) + 4;
    for (int32_t st = 0; st < max_steps && (ci != ti || cj != tj || ck != tk); ++st) {
      const double tmin_step = std::min(tmx, std::min(tmy, tmz));
      if (tmin_step > 1.0 + 1e-9) break;
      const int32_t pi = ci, pj = cj, pk = ck;
      const bool step_x = (sx != 0 && tmx <= tmin_step + 1e-12 && ci != ti);
      const bool step_y = (sy_d != 0 && tmy <= tmin_step + 1e-12 && cj != tj);
      const bool step_z = (sz_d != 0 && tmz <= tmin_step + 1e-12 && ck != tk);
      if (step_x) { ci = clampi(ci + sx, 0, nx - 1); tmx += tdx; }
      if (step_y) { cj = clampi(cj + sy_d, 0, ny - 1); tmy += tdy; }
      if (step_z) { ck = clampi(ck + sz_d, 0, nz - 1); tmz += tdz; }
      if (!step_x && !step_y && !step_z) break;
      if (sim->solid[size_t(ck) * sz + size_t(cj) * sy + size_t(ci)]) return true;
      if (ci != pi) {
        const int32_t fi = std::max(pi, ci);
        if (sim->face_open_x[size_t(pk) * sz + size_t(pj) * sy + size_t(fi)] < 0.05f ||
            sim->face_open_x[size_t(ck) * sz + size_t(cj) * sy + size_t(fi)] < 0.05f) return true;
      }
      if (cj != pj) {
        const int32_t fj = std::max(pj, cj);
        if (sim->face_open_y[size_t(pk) * sz + size_t(fj) * sy + size_t(pi)] < 0.05f ||
            sim->face_open_y[size_t(ck) * sz + size_t(fj) * sy + size_t(ci)] < 0.05f) return true;
      }
      if (ck != pk) {
        const int32_t fk = std::max(pk, ck);
        if (sim->face_open_z[size_t(fk) * sz + size_t(pj) * sy + size_t(pi)] < 0.05f ||
            sim->face_open_z[size_t(fk) * sz + size_t(cj) * sy + size_t(ci)] < 0.05f) return true;
      }
    }
    return sim->solid[size_t(tk) * sz + size_t(tj) * sy + size_t(ti)] != 0;
  };

  for (int32_t ti = 0; ti < num_tracers; ++ti) {
    float p[3] = {inout_pts_xyz[ti * 3 + 0], inout_pts_xyz[ti * 3 + 1], inout_pts_xyz[ti * 3 + 2]};
    if (!is_finite3(p)) {
      if (out_speeds_mps) out_speeds_mps[ti] = 0.0f;
      continue;
    }
    const float fx0 = (p[0] - dmin[0]) * inv_dx;
    const float fy0 = (p[1] - dmin[1]) * inv_dx;
    const float fz0 = (p[2] - dmin[2]) * inv_dx;
    if (fx0 < 0.0f || fy0 < 0.0f || fz0 < 0.0f || fx0 > float(nx) || fy0 > float(ny) || fz0 > float(nz) ||
        cell_blocked(p))
    {
      if (out_speeds_mps) out_speeds_mps[ti] = 0.0f;
      continue;
    }
    float v0[3];
    sample_mac_vel_cpu(sim->u.data(), sim->v.data(), sim->w.data(), nx, ny, nz, fx0, fy0, fz0, v0);
    const double max_disp = double(len3(v0)) * std::fabs(double(dt));
    const double raw_sub = std::ceil(max_disp / std::max(1e-5, 0.35 * double(dx)));
    const int32_t n_sub = int32_t(std::clamp(raw_sub, 1.0, 64.0));
    const float sub_dt = dt / float(n_sub);
    float last_spd = len3(v0);

    for (int32_t st = 0; st < n_sub; ++st) {
      const float fx = (p[0] - dmin[0]) * inv_dx;
      const float fy = (p[1] - dmin[1]) * inv_dx;
      const float fz = (p[2] - dmin[2]) * inv_dx;
      if (fx < 0.0f || fy < 0.0f || fz < 0.0f || fx > float(nx) || fy > float(ny) || fz > float(nz)) break;
      float vs[3], vm[3];
      sample_mac_vel_cpu(sim->u.data(), sim->v.data(), sim->w.data(), nx, ny, nz, fx, fy, fz, vs);
      const float mfx = clampf((p[0] + 0.5f * sub_dt * vs[0] - dmin[0]) * inv_dx, 0.0f, float(nx));
      const float mfy = clampf((p[1] + 0.5f * sub_dt * vs[1] - dmin[1]) * inv_dx, 0.0f, float(ny));
      const float mfz = clampf((p[2] + 0.5f * sub_dt * vs[2] - dmin[2]) * inv_dx, 0.0f, float(nz));
      sample_mac_vel_cpu(sim->u.data(), sim->v.data(), sim->w.data(), nx, ny, nz, mfx, mfy, mfz, vm);
      last_spd = len3(vm);
      const float nxt[3] = {p[0] + sub_dt * vm[0], p[1] + sub_dt * vm[1], p[2] + sub_dt * vm[2]};
      if (cell_blocked(nxt) || face_blocked_transition(p, nxt)) {
        for (int d = 0; d < 3; ++d) {
          float cand[3] = {p[0], p[1], p[2]};
          cand[d] = nxt[d];
          if (!cell_blocked(cand) && !face_blocked_transition(p, cand)) {
            p[d] = cand[d];
          }
        }
      }
      else {
        p[0] = nxt[0]; p[1] = nxt[1]; p[2] = nxt[2];
      }
    }
    inout_pts_xyz[ti * 3 + 0] = p[0];
    inout_pts_xyz[ti * 3 + 1] = p[1];
    inout_pts_xyz[ti * 3 + 2] = p[2];
    if (out_speeds_mps) out_speeds_mps[ti] = last_spd;
  }
  return ANGELO_AIRFLOW_OK;
}

}  // extern "C"
