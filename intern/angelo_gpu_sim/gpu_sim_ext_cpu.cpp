/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * Native C++17 implementations & Metal/CUDA dispatchers for:
 *  1. MLS-MPM Continuum Solver (Rotation-Invariant 3x3 SVD: Snow, Wet Sand, Mud, Viscous, Elastic)
 *  2. Parallel XPBD Hair/Cable Strands with Root Pinning & Sphere/Floor Colliders
 *  3. Reciprocal Velocity Obstacle (RVO2) Crowd Trajectory Solver
 *  4. 26-Connected Multi-Source Geodesic Voxel Dijkstra Skin Binder
 */

#include "angelo_gpu_sim_api.h"
#include "gpu_sim_internal.h"
#include "gpu_sim_parallel.hh"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <queue>
#include <vector>

#ifdef __APPLE__
extern "C" {
int32_t angelo_gpu_sim_metal_mpm(const AngeloMpmDesc *d, float *pos, float *vel, float *pstrain);
int32_t angelo_gpu_sim_metal_xpbd_strands(const AngeloXpbdStrandsDesc *d, float *pos, float *vel,
                                          const float *rest_lens, const float *spheres, int32_t nsph);
int32_t angelo_gpu_sim_metal_crowd_rvo(const AngeloCrowdRvoDesc *d, float *pos, float *vel,
                                       const float *goals, const float *obs, float *traj, int32_t *viol);
}
#endif

#ifdef ANGELO_GPUSIM_HAS_CUDA
extern "C" {
int32_t angelo_gpu_sim_cuda_mpm(const AngeloMpmDesc *d, float *pos, float *vel, float *pstrain);
int32_t angelo_gpu_sim_cuda_xpbd_strands(const AngeloXpbdStrandsDesc *d, float *pos, float *vel,
                                         const float *rest_lens, const float *spheres, int32_t nsph);
int32_t angelo_gpu_sim_cuda_crowd_rvo(const AngeloCrowdRvoDesc *d, float *pos, float *vel,
                                      const float *goals, const float *obs, float *traj, int32_t *viol);
}
#endif

namespace {

constexpr float kPi = 3.14159265358979323846f;

inline float clampf(float v, float lo, float hi) { return std::max(lo, std::min(hi, v)); }

struct Mat3 {
  float m[9];
  static Mat3 identity() { return {{1, 0, 0, 0, 1, 0, 0, 0, 1}}; }
  static Mat3 zero() { return {{0, 0, 0, 0, 0, 0, 0, 0, 0}}; }
  float &operator()(int r, int c) { return m[r * 3 + c]; }
  float operator()(int r, int c) const { return m[r * 3 + c]; }
};

inline Mat3 mat3_mul(const Mat3 &a, const Mat3 &b)
{
  Mat3 r = Mat3::zero();
  for (int i = 0; i < 3; ++i)
    for (int j = 0; j < 3; ++j)
      r(i, j) = a(i, 0) * b(0, j) + a(i, 1) * b(1, j) + a(i, 2) * b(2, j);
  return r;
}

inline Mat3 mat3_mul_t(const Mat3 &a, const Mat3 &b)
{
  Mat3 r = Mat3::zero();
  for (int i = 0; i < 3; ++i)
    for (int j = 0; j < 3; ++j)
      r(i, j) = a(i, 0) * b(j, 0) + a(i, 1) * b(j, 1) + a(i, 2) * b(j, 2);
  return r;
}

inline float mat3_det(const Mat3 &a)
{
  return a(0, 0) * (a(1, 1) * a(2, 2) - a(1, 2) * a(2, 1)) -
         a(0, 1) * (a(1, 0) * a(2, 2) - a(1, 2) * a(2, 0)) +
         a(0, 2) * (a(1, 0) * a(2, 1) - a(1, 1) * a(2, 0));
}

inline float mat3_trace(const Mat3 &a) { return a(0, 0) + a(1, 1) + a(2, 2); }

/* Rotation-invariant 3x3 SVD via 6 cyclic Jacobi sweeps on symmetric S = F^T F: F = U * diag(sig) * V^T */
inline void svd3x3(const Mat3 &F, Mat3 &U, float sig[3], Mat3 &V)
{
  Mat3 S = Mat3::zero();
  for (int r = 0; r < 3; ++r)
    for (int c = 0; c < 3; ++c)
      S(r, c) = F(0, r) * F(0, c) + F(1, r) * F(1, c) + F(2, r) * F(2, c);
  V = Mat3::identity();
  const int pairs[3][2] = {{0, 1}, {0, 2}, {1, 2}};
  for (int sw = 0; sw < 6; ++sw) {
    for (int pi = 0; pi < 3; ++pi) {
      int p = pairs[pi][0], q = pairs[pi][1];
      float spq = S(p, q);
      if (std::abs(spq) < 1e-10f) continue;
      float tau = (S(q, q) - S(p, p)) / (2.0f * spq);
      float t = (tau >= 0.0f) ? (1.0f / (tau + std::sqrt(1.0f + tau * tau)))
                              : (-1.0f / (-tau + std::sqrt(1.0f + tau * tau)));
      float cs = 1.0f / std::sqrt(1.0f + t * t), sn = t * cs;
      float spp = S(p, p), sqq = S(q, q);
      S(p, p) = cs * cs * spp - 2.0f * sn * cs * spq + sn * sn * sqq;
      S(q, q) = sn * sn * spp + 2.0f * sn * cs * spq + cs * cs * sqq;
      S(p, q) = S(q, p) = 0.0f;
      int k = 3 - p - q;
      float spk = S(p, k), sqk = S(q, k);
      S(p, k) = S(k, p) = cs * spk - sn * sqk;
      S(q, k) = S(k, q) = sn * spk + cs * sqk;
      for (int r = 0; r < 3; ++r) {
        float vp = V(r, p), vq = V(r, q);
        V(r, p) = cs * vp - sn * vq;
        V(r, q) = sn * vp + cs * vq;
      }
    }
  }
  /* Ensure det(V) = +1 */
  if (mat3_det(V) < 0.0f) {
    for (int r = 0; r < 3; ++r) V(r, 2) = -V(r, 2);
  }
  Mat3 FV = mat3_mul(F, V);
  for (int c = 0; c < 3; ++c) {
    float n2 = FV(0, c) * FV(0, c) + FV(1, c) * FV(1, c) + FV(2, c) * FV(2, c);
    sig[c] = std::sqrt(std::max(1e-10f, n2));
  }
  /* Sort singular values descending (preserving det(V) = +1) so U[:,0], U[:,1] use largest modes */
  const int sp[3][2] = {{0, 1}, {1, 2}, {0, 1}};
  for (int k = 0; k < 3; ++k) {
    int a = sp[k][0], b = sp[k][1];
    if (sig[a] < sig[b]) {
      std::swap(sig[a], sig[b]);
      for (int r = 0; r < 3; ++r) {
        float tv = V(r, a); V(r, a) = V(r, b); V(r, b) = -tv;
        float tf = FV(r, a); FV(r, a) = FV(r, b); FV(r, b) = -tf;
      }
    }
  }
  /* Compute orthonormal U from sorted FV columns */
  U = Mat3::identity();
  if (sig[0] > 1e-5f) {
    float inv0 = 1.0f / sig[0];
    U(0, 0) = FV(0, 0) * inv0; U(1, 0) = FV(1, 0) * inv0; U(2, 0) = FV(2, 0) * inv0;
    float inv1 = 1.0f / std::max(1e-5f, sig[1]);
    U(0, 1) = FV(0, 1) * inv1; U(1, 1) = FV(1, 1) * inv1; U(2, 1) = FV(2, 1) * inv1;
    /* Gram-Schmidt column 1 against column 0 */
    float d01 = U(0, 0) * U(0, 1) + U(1, 0) * U(1, 1) + U(2, 0) * U(2, 1);
    U(0, 1) -= d01 * U(0, 0); U(1, 1) -= d01 * U(1, 0); U(2, 1) -= d01 * U(2, 0);
    float n1 = std::sqrt(U(0, 1) * U(0, 1) + U(1, 1) * U(1, 1) + U(2, 1) * U(2, 1));
    if (n1 > 1e-6f) {
      U(0, 1) /= n1; U(1, 1) /= n1; U(2, 1) /= n1;
    } else {
      float ax = (std::abs(U(0, 0)) < 0.9f) ? 1.0f : 0.0f;
      float ay = 1.0f - ax;
      U(0, 1) = -U(2, 0) * ay;
      U(1, 1) = U(2, 0) * ax;
      U(2, 1) = U(0, 0) * ay - U(1, 0) * ax;
      float nn = std::sqrt(U(0, 1) * U(0, 1) + U(1, 1) * U(1, 1) + U(2, 1) * U(2, 1));
      if (nn > 1e-6f) { U(0, 1) /= nn; U(1, 1) /= nn; U(2, 1) /= nn; }
    }
    /* Column 2 = col0 x col1 guarantees right-handed det(U) = +1 */
    U(0, 2) = U(1, 0) * U(2, 1) - U(2, 0) * U(1, 1);
    U(1, 2) = U(2, 0) * U(0, 1) - U(0, 0) * U(2, 1);
    U(2, 2) = U(0, 0) * U(1, 1) - U(1, 0) * U(0, 1);
  }
  if (mat3_det(F) < 0.0f) {
    sig[2] = -sig[2];
  }
}

inline Mat3 svd_reconstruct(const Mat3 &U, const float sig[3], const Mat3 &V)
{
  Mat3 US = Mat3::zero();
  for (int r = 0; r < 3; ++r)
    for (int c = 0; c < 3; ++c)
      US(r, c) = U(r, c) * sig[c];
  return mat3_mul_t(US, V);
}

/* ==================== 1. MLS-MPM CONTINUUM SOLVER (CPU C++17) ==================== */

static int32_t mpm_cpu(const AngeloMpmDesc *d, float *pos, float *vel, float *out_pstrain)
{
  const int np = d->particle_count;
  const int n = d->grid_res;
  const int n3 = n * n * n;
  const float dx = d->domain_size_m / float(n);
  const float inv_dx = 1.0f / dx;
  const float p_vol = (dx * 0.5f) * (dx * 0.5f) * (dx * 0.5f);
  const float p_rho = (d->material_id == 0) ? 400.0f : (d->material_id == 1) ? 1600.0f :
                      (d->material_id == 2) ? 1450.0f : (d->material_id == 3) ? 1050.0f : 1000.0f;
  const float p_mass = p_vol * p_rho;
  const float E0 = std::max(100.0f, d->youngs_modulus);
  const float nu = clampf(d->poissons_ratio, 0.05f, 0.48f);
  const float mu0 = E0 / (2.0f * (1.0f + nu));
  const float lam0 = E0 * nu / ((1.0f + nu) * (1.0f - 2.0f * nu));
  /* Adaptive elastic CFL sub-stepping: c_wave = sqrt((lam + 2*mu)/rho) */
  const float c_wave = std::sqrt((lam0 + 2.0f * mu0) / p_rho);
  const int cfl_sub = int(std::ceil(d->dt * c_wave / std::max(1e-4f, 0.45f * dx)));
  const int eff_sub = std::min(48, std::max(d->substeps, cfl_sub));
  const float dt = d->dt / float(eff_sub);
  const float phi = clampf(d->friction_angle_deg, 1.0f, 80.0f) * (kPi / 180.0f);
  const float dp_alpha = std::sqrt(2.0f / 3.0f) * (2.0f * std::sin(phi)) / std::max(0.1f, 3.0f - std::sin(phi));

  std::vector<Mat3> F(static_cast<size_t>(np), Mat3::identity());
  std::vector<Mat3> C(static_cast<size_t>(np), Mat3::zero());
  std::vector<float> Jp(static_cast<size_t>(np), 1.0f);
  std::vector<float> pstrain(static_cast<size_t>(np), 0.0f);
  std::vector<float> gm(static_cast<size_t>(n3), 0.0f);
  std::vector<float> gv(static_cast<size_t>(n3) * 3, 0.0f);

  const int total_steps = d->frames * eff_sub;
  for (int step = 0; step < total_steps; ++step) {
    std::fill(gm.begin(), gm.end(), 0.0f);
    std::fill(gv.begin(), gv.end(), 0.0f);

    /* P2G */
    for (int p = 0; p < np; ++p) {
      float xp[3] = {
          (pos[p * 3 + 0] - d->domain_min[0]) * inv_dx,
          (pos[p * 3 + 1] - d->domain_min[1]) * inv_dx,
          (pos[p * 3 + 2] - d->domain_min[2]) * inv_dx,
      };
      int bx[3];
      float fx[3], w[3][3];
      for (int c = 0; c < 3; ++c) {
        xp[c] = clampf(xp[c], 2.0f, float(n) - 3.01f);
        bx[c] = int(std::floor(xp[c] - 0.5f));
        fx[c] = xp[c] - float(bx[c]);
        w[c][0] = 0.5f * (1.5f - fx[c]) * (1.5f - fx[c]);
        w[c][1] = 0.75f - (fx[c] - 1.0f) * (fx[c] - 1.0f);
        w[c][2] = 0.5f * (fx[c] - 0.5f) * (fx[c] - 0.5f);
      }

      Mat3 inc = Mat3::identity();
      for (int k = 0; k < 9; ++k) inc.m[k] += dt * C[p].m[k];
      Mat3 Fp = mat3_mul(inc, F[p]);

      Mat3 tau = Mat3::zero();
      if (d->material_id == 3) {
        float Jv = clampf(Jp[p] * (1.0f + dt * mat3_trace(C[p])), 0.5f, 2.0f);
        Jp[p] = Jv;
        float pressure = std::max(0.0f, 0.25f * lam0 * (std::pow(Jv, -3.0f) - 1.0f));
        float visc = std::max(5.0f, mu0 * 0.08f);
        for (int r = 0; r < 3; ++r)
          for (int c = 0; c < 3; ++c)
            tau(r, c) = visc * (C[p](r, c) + C[p](c, r)) - ((r == c) ? pressure : 0.0f);
        Fp = Mat3::identity();
      }
      else {
        Mat3 U, V;
        float sig[3];
        svd3x3(Fp, U, sig, V);
        for (int k = 0; k < 3; ++k) sig[k] = clampf(sig[k], 0.15f, 3.0f);

        float hard = (d->material_id == 0) ? std::exp(clampf(d->hardening * (1.0f - Jp[p]), -1.5f, 3.5f)) : 1.0f;
        float mu = mu0 * hard;
        float lam = lam0 * hard;

        if (d->material_id == 0) {
          /* SNOW (Stomakhin 2013): rotation-invariant singular-value clamp [1 - 0.025, 1 + 0.0075] */
          float ratio = 1.0f;
          for (int k = 0; k < 3; ++k) {
            float sc = clampf(sig[k], 1.0f - 0.025f, 1.0f + 0.0075f);
            ratio *= sig[k] / sc;
            pstrain[p] += std::abs(sig[k] - sc);
            sig[k] = sc;
          }
          Jp[p] = clampf(Jp[p] * ratio, 0.4f, 2.5f);
        }
        else if (d->material_id == 1) {
          /* WET_SAND (Klar 2016): Drucker-Prager friction cone in Hencky log-strain space */
          float e[3] = {std::log(sig[0]), std::log(sig[1]), std::log(sig[2])};
          float tr = e[0] + e[1] + e[2];
          if (tr > 0.0f) {
            pstrain[p] += tr;
            sig[0] = sig[1] = sig[2] = 1.0f;
          }
          else {
            float mean = tr / 3.0f;
            float dev[3] = {e[0] - mean, e[1] - mean, e[2] - mean};
            float dn = std::sqrt(dev[0] * dev[0] + dev[1] * dev[1] + dev[2] * dev[2]);
            float dg = dn + ((3.0f * lam + 2.0f * mu) / std::max(1.0f, 2.0f * mu)) * dp_alpha * tr;
            if (dg > 0.0f && dn > 1e-6f) {
              float sc = std::max(0.0f, 1.0f - dg / dn);
              pstrain[p] += dg;
              for (int k = 0; k < 3; ++k) sig[k] = std::exp(mean + dev[k] * sc);
            }
          }
        }
        else if (d->material_id == 2) {
          /* MUD: Von Mises deviatoric yield preserving exact rotation & volume */
          float e[3] = {std::log(sig[0]), std::log(sig[1]), std::log(sig[2])};
          float mean = (e[0] + e[1] + e[2]) / 3.0f;
          float dev[3] = {e[0] - mean, e[1] - mean, e[2] - mean};
          float dn = std::sqrt(dev[0] * dev[0] + dev[1] * dev[1] + dev[2] * dev[2]);
          float max_dn = std::max(0.01f, d->yield_stress / std::max(1.0f, 2.0f * mu));
          if (dn > max_dn && dn > 1e-6f) {
            float sc = max_dn / dn;
            pstrain[p] += (dn - max_dn);
            for (int k = 0; k < 3; ++k) sig[k] = std::exp(mean + dev[k] * sc);
          }
        }
        Fp = svd_reconstruct(U, sig, V);
        Mat3 B = mat3_mul_t(Fp, Fp);
        float vol_term = lam * std::log(clampf(sig[0] * sig[1] * sig[2], 0.15f, 4.0f));
        for (int r = 0; r < 3; ++r)
          for (int c = 0; c < 3; ++c)
            tau(r, c) = mu * (B(r, c) - (r == c ? 1.0f : 0.0f)) + (r == c ? vol_term : 0.0f);
      }
      F[p] = Fp;

      const float stress_k = -dt * p_vol * 4.0f * inv_dx * inv_dx;
      Mat3 affine;
      for (int k = 0; k < 9; ++k) affine.m[k] = stress_k * tau.m[k] + p_mass * C[p].m[k];
      const float vx = vel[p * 3 + 0], vy = vel[p * 3 + 1], vz = vel[p * 3 + 2];

      for (int oz = 0; oz < 3; ++oz) {
        int gz = bx[2] + oz;
        if (gz < 0 || gz >= n) continue;
        float wz = w[2][oz], dz_m = (float(oz) - fx[2]) * dx;
        for (int oy = 0; oy < 3; ++oy) {
          int gy = bx[1] + oy;
          if (gy < 0 || gy >= n) continue;
          float wyz = w[1][oy] * wz, dy_m = (float(oy) - fx[1]) * dx;
          for (int ox = 0; ox < 3; ++ox) {
            int gx = bx[0] + ox;
            if (gx < 0 || gx >= n) continue;
            float wt = w[0][ox] * wyz, dx_m = (float(ox) - fx[0]) * dx;
            int idx = (gz * n + gy) * n + gx;
            gm[idx] += wt * p_mass;
            gv[idx * 3 + 0] += wt * (p_mass * vx + affine(0, 0) * dx_m + affine(0, 1) * dy_m + affine(0, 2) * dz_m);
            gv[idx * 3 + 1] += wt * (p_mass * vy + affine(1, 0) * dx_m + affine(1, 1) * dy_m + affine(1, 2) * dz_m);
            gv[idx * 3 + 2] += wt * (p_mass * vz + affine(2, 0) * dx_m + affine(2, 1) * dy_m + affine(2, 2) * dz_m);
          }
        }
      }
    }

    /* Grid update & boundary friction (explicitly zero low-mass nodes for exact GPU parity) */
    const float bound_fric = (d->material_id == 3) ? 0.05f : 0.45f;
    for (int gz = 0; gz < n; ++gz) {
      for (int gy = 0; gy < n; ++gy) {
        for (int gx = 0; gx < n; ++gx) {
          int idx = (gz * n + gy) * n + gx;
          float m = gm[idx];
          if (m <= 1e-12f) {
            gv[idx * 3 + 0] = gv[idx * 3 + 1] = gv[idx * 3 + 2] = 0.0f;
            continue;
          }
          float vx = gv[idx * 3 + 0] / m + dt * d->gravity[0];
          float vy = gv[idx * 3 + 1] / m + dt * d->gravity[1];
          float vz = gv[idx * 3 + 2] / m + dt * d->gravity[2];
          if (gx < 2 && vx < 0.0f) { vx = 0.0f; vy *= (1.0f - bound_fric); vz *= (1.0f - bound_fric); }
          if (gx > n - 3 && vx > 0.0f) { vx = 0.0f; vy *= (1.0f - bound_fric); vz *= (1.0f - bound_fric); }
          if (gy < 2 && vy < 0.0f) { vy = 0.0f; vx *= (1.0f - bound_fric); vz *= (1.0f - bound_fric); }
          if (gy > n - 3 && vy > 0.0f) { vy = 0.0f; vx *= (1.0f - bound_fric); vz *= (1.0f - bound_fric); }
          if (gz < 2 && vz < 0.0f) { vz = 0.0f; vx *= (1.0f - bound_fric); vy *= (1.0f - bound_fric); }
          if (gz > n - 3 && vz > 0.0f) { vz = 0.0f; vx *= (1.0f - bound_fric); vy *= (1.0f - bound_fric); }
          gv[idx * 3 + 0] = clampf(vx, -20.0f, 20.0f);
          gv[idx * 3 + 1] = clampf(vy, -20.0f, 20.0f);
          gv[idx * 3 + 2] = clampf(vz, -20.0f, 20.0f);
        }
      }
    }

    /* G2P */
    const float apic_k = 4.0f * inv_dx * inv_dx;
    for (int p = 0; p < np; ++p) {
      float xp[3] = {
          (pos[p * 3 + 0] - d->domain_min[0]) * inv_dx,
          (pos[p * 3 + 1] - d->domain_min[1]) * inv_dx,
          (pos[p * 3 + 2] - d->domain_min[2]) * inv_dx,
      };
      int bx[3];
      float fx[3], w[3][3];
      for (int c = 0; c < 3; ++c) {
        xp[c] = clampf(xp[c], 2.0f, float(n) - 3.01f);
        bx[c] = int(std::floor(xp[c] - 0.5f));
        fx[c] = xp[c] - float(bx[c]);
        w[c][0] = 0.5f * (1.5f - fx[c]) * (1.5f - fx[c]);
        w[c][1] = 0.75f - (fx[c] - 1.0f) * (fx[c] - 1.0f);
        w[c][2] = 0.5f * (fx[c] - 0.5f) * (fx[c] - 0.5f);
      }
      float nv[3] = {0.0f, 0.0f, 0.0f};
      Mat3 nC = Mat3::zero();
      for (int oz = 0; oz < 3; ++oz) {
        int gz = bx[2] + oz;
        if (gz < 0 || gz >= n) continue;
        float wz = w[2][oz], dz_m = (float(oz) - fx[2]) * dx;
        for (int oy = 0; oy < 3; ++oy) {
          int gy = bx[1] + oy;
          if (gy < 0 || gy >= n) continue;
          float wyz = w[1][oy] * wz, dy_m = (float(oy) - fx[1]) * dx;
          for (int ox = 0; ox < 3; ++ox) {
            int gx = bx[0] + ox;
            if (gx < 0 || gx >= n) continue;
            float wt = w[0][ox] * wyz, dx_m = (float(ox) - fx[0]) * dx;
            int idx = (gz * n + gy) * n + gx;
            float gvx = gv[idx * 3 + 0], gvy = gv[idx * 3 + 1], gvz = gv[idx * 3 + 2];
            nv[0] += wt * gvx; nv[1] += wt * gvy; nv[2] += wt * gvz;
            float k = wt * apic_k;
            nC(0, 0) += k * gvx * dx_m; nC(0, 1) += k * gvx * dy_m; nC(0, 2) += k * gvx * dz_m;
            nC(1, 0) += k * gvy * dx_m; nC(1, 1) += k * gvy * dy_m; nC(1, 2) += k * gvy * dz_m;
            nC(2, 0) += k * gvz * dx_m; nC(2, 1) += k * gvz * dy_m; nC(2, 2) += k * gvz * dz_m;
          }
        }
      }
      vel[p * 3 + 0] = nv[0]; vel[p * 3 + 1] = nv[1]; vel[p * 3 + 2] = nv[2];
      C[p] = nC;
      for (int c = 0; c < 3; ++c) {
        float np_c = pos[p * 3 + c] + dt * nv[c];
        float lo = d->domain_min[c] + 2.0f * dx;
        float hi = d->domain_min[c] + d->domain_size_m - 2.01f * dx;
        pos[p * 3 + c] = clampf(np_c, lo, hi);
      }
    }
  }

  if (out_pstrain) std::memcpy(out_pstrain, pstrain.data(), static_cast<size_t>(np) * sizeof(float));
  return ANGELO_GPUSIM_BACKEND_CPU;
}

/* ==================== 2. XPBD STRAND SOLVER (CPU C++17) ==================== */

static int32_t xpbd_strands_cpu(const AngeloXpbdStrandsDesc *d, float *pos, float *vel,
                                const float *rest_lens, const float *spheres, int32_t nsph)
{
  const int ns = d->num_strands, np = d->pts_per_strand;
  const int ns_safe = (spheres && nsph > 0) ? nsph : 0;
  const float dt = d->dt / float(d->substeps);
  const float inv_dt = 1.0f / std::max(1e-6f, dt);
  const float damp = std::exp(-std::max(0.0f, d->damping) * dt);
  const float alpha_s = std::max(0.0f, d->compliance_stretch) / (dt * dt);
  const float alpha_b = std::max(0.0f, d->compliance_bend) / (dt * dt);
  std::vector<float> prev(static_cast<size_t>(ns) * static_cast<size_t>(np) * 3);

  for (int f = 0; f < d->frames * d->substeps; ++f) {
    for (int s = 0; s < ns; ++s) {
      float *sp = pos + static_cast<size_t>(s) * np * 3;
      float *sv = vel + static_cast<size_t>(s) * np * 3;
      float *pp = prev.data() + static_cast<size_t>(s) * np * 3;
      const float *rl = rest_lens + static_cast<size_t>(s) * (np - 1);

      for (int i = 0; i < np; ++i) {
        pp[i * 3 + 0] = sp[i * 3 + 0]; pp[i * 3 + 1] = sp[i * 3 + 1]; pp[i * 3 + 2] = sp[i * 3 + 2];
        if (i == 0) continue;
        sv[i * 3 + 0] = (sv[i * 3 + 0] + (d->gravity[0] + d->wind[0]) * dt) * damp;
        sv[i * 3 + 1] = (sv[i * 3 + 1] + (d->gravity[1] + d->wind[1]) * dt) * damp;
        sv[i * 3 + 2] = (sv[i * 3 + 2] + (d->gravity[2] + d->wind[2]) * dt) * damp;
        sp[i * 3 + 0] += sv[i * 3 + 0] * dt;
        sp[i * 3 + 1] += sv[i * 3 + 1] * dt;
        sp[i * 3 + 2] += sv[i * 3 + 2] * dt;
      }

      for (int it = 0; it < d->iters; ++it) {
        for (int i = 0; i < np - 1; ++i) {
          float w0 = (i == 0) ? 0.0f : 1.0f;
          float dx = sp[(i + 1) * 3 + 0] - sp[i * 3 + 0];
          float dy = sp[(i + 1) * 3 + 1] - sp[i * 3 + 1];
          float dz = sp[(i + 1) * 3 + 2] - sp[i * 3 + 2];
          float len = std::sqrt(dx * dx + dy * dy + dz * dz);
          if (len > 1e-6f) {
            float err = (len - rl[i]) / ((w0 + 1.0f + alpha_s) * len);
            sp[i * 3 + 0] += w0 * err * dx; sp[i * 3 + 1] += w0 * err * dy; sp[i * 3 + 2] += w0 * err * dz;
            sp[(i + 1) * 3 + 0] -= err * dx; sp[(i + 1) * 3 + 1] -= err * dy; sp[(i + 1) * 3 + 2] -= err * dz;
          }
        }
        for (int i = 0; i < np - 2; ++i) {
          float w0 = (i == 0) ? 0.0f : 1.0f;
          float rest2 = rl[i] + rl[i + 1];
          float dx = sp[(i + 2) * 3 + 0] - sp[i * 3 + 0];
          float dy = sp[(i + 2) * 3 + 1] - sp[i * 3 + 1];
          float dz = sp[(i + 2) * 3 + 2] - sp[i * 3 + 2];
          float len = std::sqrt(dx * dx + dy * dy + dz * dz);
          if (len > 1e-6f && len < rest2) {
            float err = (len - rest2) / ((w0 + 1.0f + alpha_b) * len);
            sp[i * 3 + 0] += w0 * err * dx; sp[i * 3 + 1] += w0 * err * dy; sp[i * 3 + 2] += w0 * err * dz;
            sp[(i + 2) * 3 + 0] -= err * dx; sp[(i + 2) * 3 + 1] -= err * dy; sp[(i + 2) * 3 + 2] -= err * dz;
          }
        }
        for (int i = 1; i < np; ++i) {
          if (sp[i * 3 + 2] < d->floor_z) sp[i * 3 + 2] = d->floor_z;
          for (int k = 0; k < ns_safe; ++k) {
            float cx = spheres[k * 4 + 0], cy = spheres[k * 4 + 1], cz = spheres[k * 4 + 2], cr = spheres[k * 4 + 3];
            float rx = sp[i * 3 + 0] - cx, ry = sp[i * 3 + 1] - cy, rz = sp[i * 3 + 2] - cz;
            float dist = std::sqrt(rx * rx + ry * ry + rz * rz);
            if (dist < cr && dist > 1e-6f) {
              float sc = cr / dist;
              sp[i * 3 + 0] = cx + rx * sc; sp[i * 3 + 1] = cy + ry * sc; sp[i * 3 + 2] = cz + rz * sc;
            }
          }
        }
      }
      for (int i = 1; i < np; ++i) {
        sv[i * 3 + 0] = clampf((sp[i * 3 + 0] - pp[i * 3 + 0]) * inv_dt, -25.0f, 25.0f);
        sv[i * 3 + 1] = clampf((sp[i * 3 + 1] - pp[i * 3 + 1]) * inv_dt, -25.0f, 25.0f);
        sv[i * 3 + 2] = clampf((sp[i * 3 + 2] - pp[i * 3 + 2]) * inv_dt, -25.0f, 25.0f);
      }
    }
  }
  return ANGELO_GPUSIM_BACKEND_CPU;
}

/* ==================== 3. RVO2 CROWD STEPPER (CPU C++17) ==================== */

static int32_t crowd_rvo_cpu(const AngeloCrowdRvoDesc *d, float *pos, float *vel,
                             const float *goals, const float *obs, float *traj, int32_t *out_viol)
{
  const int na = d->agent_count;
  const int no = (obs && d->obstacle_count > 0) ? d->obstacle_count : 0;
  const float r2_min = (2.0f * d->radius) * (2.0f * d->radius);
  const float nd2 = d->neighbor_dist * d->neighbor_dist;
  const float inv_tau = 1.0f / std::max(0.05f, d->time_horizon);
  std::vector<float> next_vel(static_cast<size_t>(na) * 2);
  int32_t viol = 0;

  for (int f = 0; f < d->frames; ++f) {
    for (int i = 0; i < na; ++i) {
      float px = pos[i * 2 + 0], py = pos[i * 2 + 1];
      float vx = vel[i * 2 + 0], vy = vel[i * 2 + 1];
      float gx = goals[i * 2 + 0] - px, gy = goals[i * 2 + 1] - py;
      float gd = std::sqrt(gx * gx + gy * gy);
      float pvx = (gd > 1e-4f) ? (gx / gd) * std::min(d->max_speed, gd / std::max(0.05f, d->dt)) : 0.0f;
      float pvy = (gd > 1e-4f) ? (gy / gd) * std::min(d->max_speed, gd / std::max(0.05f, d->dt)) : 0.0f;

      float avx = pvx, avy = pvy;
      for (int j = 0; j < na; ++j) {
        if (i == j) continue;
        float rx = pos[j * 2 + 0] - px, ry = pos[j * 2 + 1] - py;
        float d2 = rx * rx + ry * ry;
        if (d2 > nd2) continue;
        float comb_r = 2.0f * d->radius * 1.12f;
        if (d2 < 1e-9f) {
          if (i < j) viol += 1;
          float ang = float((i * 131 + j * 17) & 255) * (2.0f * kPi / 256.0f);
          avx -= std::cos(ang) * comb_r * inv_tau;
          avy -= std::sin(ang) * comb_r * inv_tau;
          continue;
        }
        float dist = std::sqrt(d2);
        if (d2 < r2_min * 0.85f && i < j) viol += 1;
        float rvx = vx - vel[j * 2 + 0], rvy = vy - vel[j * 2 + 1];
        float nx = rx / dist, ny = ry / dist;
        float approach = rvx * nx + rvy * ny;
        if (dist < comb_r) {
          float push = (comb_r - dist) * inv_tau * 1.4f;
          avx -= nx * push; avy -= ny * push;
        }
        else if (approach > 0.0f) {
          float ttc = (dist - comb_r) / std::max(1e-4f, approach);
          if (ttc < d->time_horizon) {
            float w = 0.5f * (d->time_horizon - ttc) * inv_tau * d->max_speed;
            avx += (-nx * 0.7f - ny * 0.7f) * w;
            avy += (-ny * 0.7f + nx * 0.7f) * w;
          }
        }
      }
      for (int k = 0; k < no; ++k) {
        float ox = obs[k * 3 + 0] - px, oy = obs[k * 3 + 1] - py, orad = obs[k * 3 + 2] + d->radius * 1.15f;
        float dist = std::sqrt(ox * ox + oy * oy);
        if (dist < orad + d->radius && dist > 1e-5f) {
          float nx = ox / dist, ny = oy / dist;
          float push = (orad + d->radius - dist) * inv_tau * 2.0f;
          avx += (-nx * 0.85f - ny * 0.52f) * push;
          avy += (-ny * 0.85f + nx * 0.52f) * push;
        }
      }
      float nvx = vx * 0.35f + avx * 0.65f, nvy = vy * 0.35f + avy * 0.65f;
      float sp = std::sqrt(nvx * nvx + nvy * nvy);
      if (sp > d->max_speed && sp > 1e-6f) { nvx *= d->max_speed / sp; nvy *= d->max_speed / sp; }
      next_vel[i * 2 + 0] = nvx; next_vel[i * 2 + 1] = nvy;
    }
    for (int i = 0; i < na; ++i) {
      vel[i * 2 + 0] = next_vel[i * 2 + 0]; vel[i * 2 + 1] = next_vel[i * 2 + 1];
      pos[i * 2 + 0] += vel[i * 2 + 0] * d->dt; pos[i * 2 + 1] += vel[i * 2 + 1] * d->dt;
      if (traj) {
        traj[(static_cast<size_t>(f) * na + i) * 2 + 0] = pos[i * 2 + 0];
        traj[(static_cast<size_t>(f) * na + i) * 2 + 1] = pos[i * 2 + 1];
      }
    }
  }
  if (out_viol) *out_viol = viol;
  return ANGELO_GPUSIM_BACKEND_CPU;
}

/* ==================== 4. GEODESIC VOXEL DIJKSTRA SKINNING (CPU C++17) ==================== */

static int32_t geodesic_voxel_cpu(const AngeloGeodesicVoxelDesc *d,
                                  const uint8_t *solid_mask,
                                  const int32_t *bone_seed_voxels,
                                  const int32_t *bone_seed_offsets,
                                  const float *vert_pos,
                                  float *out_weights)
{
  const int n = d->grid_res, n2 = n * n, n3 = n2 * n;
  const int nb = d->num_bones, nv = d->num_verts, nseeds = d->num_seeds;
  const float inv_vs = 1.0f / std::max(1e-6f, d->voxel_size);
  constexpr float kInf = 1e20f;

  int dxyz[26][3];
  float dlen[26];
  int cnt = 0;
  for (int dz = -1; dz <= 1; ++dz)
    for (int dy = -1; dy <= 1; ++dy)
      for (int dx = -1; dx <= 1; ++dx)
        if (dx || dy || dz) {
          dxyz[cnt][0] = dx; dxyz[cnt][1] = dy; dxyz[cnt][2] = dz;
          dlen[cnt] = std::sqrt(float(dx * dx + dy * dy + dz * dz)) * d->voxel_size;
          cnt++;
        }

  std::vector<int32_t> vert_vox(static_cast<size_t>(nv), 0);
  for (int v = 0; v < nv; ++v) {
    const float vx = vert_pos[v * 3 + 0];
    const float vy = vert_pos[v * 3 + 1];
    const float vz = vert_pos[v * 3 + 2];
    int gx = int(clampf((vx - d->domain_min[0]) * inv_vs, 0.0f, float(n - 1)));
    int gy = int(clampf((vy - d->domain_min[1]) * inv_vs, 0.0f, float(n - 1)));
    int gz = int(clampf((vz - d->domain_min[2]) * inv_vs, 0.0f, float(n - 1)));
    int idx = gz * n2 + gy * n + gx;
    if (!solid_mask[idx]) {
      float best = 1e30f;
      for (int oz = -2; oz <= 2; ++oz) {
        const int nz = gz + oz;
        if (nz < 0 || nz >= n) continue;
        const float dz = (d->domain_min[2] + (float(nz) + 0.5f) * d->voxel_size) - vz;
        for (int oy = -2; oy <= 2; ++oy) {
          const int ny = gy + oy;
          if (ny < 0 || ny >= n) continue;
          const float dy = (d->domain_min[1] + (float(ny) + 0.5f) * d->voxel_size) - vy;
          for (int ox = -2; ox <= 2; ++ox) {
            const int nx = gx + ox;
            if (nx < 0 || nx >= n) continue;
            const int ni = nz * n2 + ny * n + nx;
            if (solid_mask[ni]) {
              const float dx = (d->domain_min[0] + (float(nx) + 0.5f) * d->voxel_size) - vx;
              const float dd = dx * dx + dy * dy + dz * dz;
              if (dd < best) { best = dd; idx = ni; }
            }
          }
        }
      }
    }
    vert_vox[v] = idx;
  }

  std::vector<float> raw_w(static_cast<size_t>(nv) * static_cast<size_t>(nb), 0.0f);
  using Pair = std::pair<float, int32_t>;
  const float pwr = clampf(d->falloff, 0.5f, 8.0f);

  angelo_gpu_sim::parallel_for(nb, [&](int32_t bs, int32_t be) {
    std::vector<float> dist_grid(static_cast<size_t>(n3), kInf);
    for (int b = bs; b < be; ++b) {
      std::fill(dist_grid.begin(), dist_grid.end(), kInf);
      std::priority_queue<Pair, std::vector<Pair>, std::greater<Pair>> pq;
      int s0 = std::max(0, std::min(nseeds, bone_seed_offsets[b]));
      int s1 = std::max(s0, std::min(nseeds, bone_seed_offsets[b + 1]));
      for (int s = s0; s < s1; ++s) {
        int vi = bone_seed_voxels[s];
        if (vi >= 0 && vi < n3) { dist_grid[vi] = 0.0f; pq.emplace(0.0f, vi); }
      }
      while (!pq.empty()) {
        auto [cd, u] = pq.top();
        pq.pop();
        if (cd > dist_grid[u]) continue;
        int uz = u / n2, rem = u - uz * n2, uy = rem / n, ux = rem - uy * n;
        for (int k = 0; k < 26; ++k) {
          int dx = dxyz[k][0], dy = dxyz[k][1], dz = dxyz[k][2];
          int nx = ux + dx, ny = uy + dy, nz = uz + dz;
          if (nx < 0 || nx >= n || ny < 0 || ny >= n || nz < 0 || nz >= n) continue;
          int ni = nz * n2 + ny * n + nx;
          if (!solid_mask[ni]) continue; /* Strictly impassable exterior air gaps (zero cross-gap bleed) */
          if (std::abs(dx) + std::abs(dy) + std::abs(dz) > 1) {
            bool bridge = (dx && solid_mask[uz * n2 + uy * n + nx]) ||
                          (dy && solid_mask[uz * n2 + ny * n + ux]) ||
                          (dz && solid_mask[nz * n2 + uy * n + ux]);
            if (!bridge) continue;
          }
          float nd = cd + dlen[k];
          if (nd < dist_grid[ni]) { dist_grid[ni] = nd; pq.emplace(nd, ni); }
        }
      }
      for (int v = 0; v < nv; ++v) {
        float gd = dist_grid[vert_vox[v]];
        raw_w[static_cast<size_t>(v) * nb + b] = (gd < 1e10f) ? (1.0f / std::pow(gd + d->voxel_size * 0.25f, pwr)) : 0.0f;
      }
    }
  }, 1);
  /* Precompute bone seed centroids only if any disconnected/unreached vertex needs Euclidean fallback */
  bool any_unreached = false;
  for (int v = 0; v < nv && !any_unreached; ++v) {
    float s = 0.0f;
    for (int b = 0; b < nb; ++b) s += raw_w[static_cast<size_t>(v) * nb + b];
    if (s <= 1e-12f) any_unreached = true;
  }
  if (any_unreached) {
    std::vector<float> bctr(static_cast<size_t>(nb) * 3, 0.0f);
    std::vector<uint8_t> has_seed(static_cast<size_t>(nb), 0);
    for (int b = 0; b < nb; ++b) {
      int s0 = std::max(0, std::min(nseeds, bone_seed_offsets[b]));
      int s1 = std::max(s0, std::min(nseeds, bone_seed_offsets[b + 1]));
      int cnt_s = 0;
      for (int s = s0; s < s1; ++s) {
        int vi = bone_seed_voxels[s];
        if (vi < 0 || vi >= n3) continue;
        int sz = vi / n2, srem = vi - sz * n2, sy = srem / n, sx = srem - sy * n;
        bctr[b * 3 + 0] += d->domain_min[0] + (float(sx) + 0.5f) * d->voxel_size;
        bctr[b * 3 + 1] += d->domain_min[1] + (float(sy) + 0.5f) * d->voxel_size;
        bctr[b * 3 + 2] += d->domain_min[2] + (float(sz) + 0.5f) * d->voxel_size;
        cnt_s++;
      }
      if (cnt_s > 0) {
        has_seed[b] = 1;
        bctr[b * 3 + 0] /= float(cnt_s);
        bctr[b * 3 + 1] /= float(cnt_s);
        bctr[b * 3 + 2] /= float(cnt_s);
      }
    }
    for (int v = 0; v < nv; ++v) {
      float s = 0.0f;
      for (int b = 0; b < nb; ++b) s += raw_w[static_cast<size_t>(v) * nb + b];
      if (s > 1e-12f) continue;
      for (int b = 0; b < nb; ++b) {
        if (!has_seed[b]) continue;
        float ex = vert_pos[v * 3 + 0] - bctr[b * 3 + 0];
        float ey = vert_pos[v * 3 + 1] - bctr[b * 3 + 1];
        float ez = vert_pos[v * 3 + 2] - bctr[b * 3 + 2];
        float ed = std::sqrt(ex * ex + ey * ey + ez * ez);
        raw_w[static_cast<size_t>(v) * nb + b] = 1.0f / std::pow(ed + d->voxel_size * 0.25f, pwr);
      }
    }
  }
  for (int v = 0; v < nv; ++v) {
    float s = 0.0f;
    for (int b = 0; b < nb; ++b) s += raw_w[static_cast<size_t>(v) * nb + b];
    float inv_s = (s > 1e-12f) ? (1.0f / s) : 0.0f;
    for (int b = 0; b < nb; ++b) out_weights[static_cast<size_t>(v) * nb + b] = raw_w[static_cast<size_t>(v) * nb + b] * inv_s;
  }
  return ANGELO_GPUSIM_BACKEND_CPU;
}

}  // namespace

extern "C" {

ANGELO_GPUSIM_API int32_t angelo_gpu_sim_mpm_run(const AngeloMpmDesc *desc,
                                                 float *inout_pos,
                                                 float *inout_vel,
                                                 float *out_plastic_strain,
                                                 int32_t backend)
{
  if (!desc || !inout_pos || !inout_vel || desc->particle_count < 1 || desc->particle_count > 131072 ||
      desc->grid_res < 8 || desc->grid_res > 96 || desc->frames < 1 || desc->frames > 240 ||
      desc->substeps < 1 || desc->substeps > 32 || !std::isfinite(desc->dt) || desc->dt <= 0.0f ||
      !std::isfinite(desc->domain_size_m) || desc->domain_size_m <= 1e-4f ||
      !std::isfinite(desc->youngs_modulus) || !std::isfinite(desc->poissons_ratio) ||
      !std::isfinite(desc->domain_min[0]) || !std::isfinite(desc->domain_min[1]) || !std::isfinite(desc->domain_min[2]) ||
      !std::isfinite(desc->gravity[0]) || !std::isfinite(desc->gravity[1]) || !std::isfinite(desc->gravity[2]))
  {
    return -1;
  }
#ifdef __APPLE__
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_METAL) {
    int32_t rc = angelo_gpu_sim_metal_mpm(desc, inout_pos, inout_vel, out_plastic_strain);
    if (rc > 0) return rc;
    if (backend == ANGELO_GPUSIM_BACKEND_METAL) return rc;
  }
#endif
#ifdef ANGELO_GPUSIM_HAS_CUDA
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_CUDA) {
    int32_t rc = angelo_gpu_sim_cuda_mpm(desc, inout_pos, inout_vel, out_plastic_strain);
    if (rc > 0) return rc;
    if (backend == ANGELO_GPUSIM_BACKEND_CUDA) return rc;
  }
#endif
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_HIP) {
    if (const AngeloGpuSimBackendVTable *hip = angelo_gpu_sim_hip_vtable()) {
      if (hip->mpm) {
        int32_t rc = hip->mpm(desc, inout_pos, inout_vel, out_plastic_strain);
        if (rc > 0) return rc;
        if (backend == ANGELO_GPUSIM_BACKEND_HIP) return rc;
      }
    }
    else if (backend == ANGELO_GPUSIM_BACKEND_HIP) return -20;
  }
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_ONEAPI) {
    if (const AngeloGpuSimBackendVTable *oa = angelo_gpu_sim_oneapi_vtable()) {
      if (oa->mpm) {
        int32_t rc = oa->mpm(desc, inout_pos, inout_vel, out_plastic_strain);
        if (rc > 0) return rc;
        if (backend == ANGELO_GPUSIM_BACKEND_ONEAPI) return rc;
      }
    }
    else if (backend == ANGELO_GPUSIM_BACKEND_ONEAPI) return -21;
  }
  return mpm_cpu(desc, inout_pos, inout_vel, out_plastic_strain);
}

ANGELO_GPUSIM_API int32_t angelo_gpu_sim_xpbd_strands_run(const AngeloXpbdStrandsDesc *desc,
                                                          float *inout_pos,
                                                          float *inout_vel,
                                                          const float *rest_lens,
                                                          const float *spheres_xyzd,
                                                          int32_t num_spheres,
                                                          int32_t backend)
{
  if (!desc || !inout_pos || !inout_vel || !rest_lens || desc->num_strands < 1 ||
      desc->pts_per_strand < 2 || desc->pts_per_strand > 128 || desc->frames < 1 ||
      desc->substeps < 1 || desc->iters < 1 || num_spheres < 0 ||
      !std::isfinite(desc->dt) || desc->dt <= 1e-6f ||
      !std::isfinite(desc->compliance_stretch) || desc->compliance_stretch < 0.0f ||
      !std::isfinite(desc->compliance_bend) || desc->compliance_bend < 0.0f)
  {
    return -1;
  }
#ifdef __APPLE__
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_METAL) {
    int32_t rc = angelo_gpu_sim_metal_xpbd_strands(desc, inout_pos, inout_vel, rest_lens, spheres_xyzd, num_spheres);
    if (rc > 0) return rc;
    if (backend == ANGELO_GPUSIM_BACKEND_METAL) return rc;
  }
#endif
#ifdef ANGELO_GPUSIM_HAS_CUDA
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_CUDA) {
    int32_t rc = angelo_gpu_sim_cuda_xpbd_strands(desc, inout_pos, inout_vel, rest_lens, spheres_xyzd, num_spheres);
    if (rc > 0) return rc;
    if (backend == ANGELO_GPUSIM_BACKEND_CUDA) return rc;
  }
#endif
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_HIP) {
    if (const AngeloGpuSimBackendVTable *hip = angelo_gpu_sim_hip_vtable()) {
      if (hip->xpbd_strands) {
        int32_t rc = hip->xpbd_strands(desc, inout_pos, inout_vel, rest_lens, spheres_xyzd, num_spheres);
        if (rc > 0) return rc;
        if (backend == ANGELO_GPUSIM_BACKEND_HIP) return rc;
      }
    }
    else if (backend == ANGELO_GPUSIM_BACKEND_HIP) return -20;
  }
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_ONEAPI) {
    if (const AngeloGpuSimBackendVTable *oa = angelo_gpu_sim_oneapi_vtable()) {
      if (oa->xpbd_strands) {
        int32_t rc = oa->xpbd_strands(desc, inout_pos, inout_vel, rest_lens, spheres_xyzd, num_spheres);
        if (rc > 0) return rc;
        if (backend == ANGELO_GPUSIM_BACKEND_ONEAPI) return rc;
      }
    }
    else if (backend == ANGELO_GPUSIM_BACKEND_ONEAPI) return -21;
  }
  return xpbd_strands_cpu(desc, inout_pos, inout_vel, rest_lens, spheres_xyzd, num_spheres);
}

ANGELO_GPUSIM_API int32_t angelo_gpu_sim_crowd_rvo_run(const AngeloCrowdRvoDesc *desc,
                                                       float *inout_pos_xy,
                                                       float *inout_vel_xy,
                                                       const float *goals_xy,
                                                       const float *obstacles_xyr,
                                                       float *out_traj_xy,
                                                       int32_t *out_min_sep_viol,
                                                       int32_t backend)
{
  if (!desc || !inout_pos_xy || !inout_vel_xy || !goals_xy || desc->agent_count < 1 ||
      desc->agent_count > 65536 || desc->frames < 1 || desc->frames > 600 ||
      desc->obstacle_count < 0 || desc->obstacle_count > 4096 ||
      !std::isfinite(desc->dt) || desc->dt <= 0.0f ||
      !std::isfinite(desc->radius) || desc->radius < 0.0f ||
      !std::isfinite(desc->max_speed) || desc->max_speed < 0.0f)
  {
    return -1;
  }
#ifdef __APPLE__
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_METAL) {
    int32_t rc = angelo_gpu_sim_metal_crowd_rvo(desc, inout_pos_xy, inout_vel_xy, goals_xy,
                                                obstacles_xyr, out_traj_xy, out_min_sep_viol);
    if (rc > 0) return rc;
    if (backend == ANGELO_GPUSIM_BACKEND_METAL) return rc;
  }
#endif
#ifdef ANGELO_GPUSIM_HAS_CUDA
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_CUDA) {
    int32_t rc = angelo_gpu_sim_cuda_crowd_rvo(desc, inout_pos_xy, inout_vel_xy, goals_xy,
                                               obstacles_xyr, out_traj_xy, out_min_sep_viol);
    if (rc > 0) return rc;
    if (backend == ANGELO_GPUSIM_BACKEND_CUDA) return rc;
  }
#endif
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_HIP) {
    if (const AngeloGpuSimBackendVTable *hip = angelo_gpu_sim_hip_vtable()) {
      if (hip->crowd_rvo) {
        int32_t rc = hip->crowd_rvo(desc, inout_pos_xy, inout_vel_xy, goals_xy,
                                    obstacles_xyr, out_traj_xy, out_min_sep_viol);
        if (rc > 0) return rc;
        if (backend == ANGELO_GPUSIM_BACKEND_HIP) return rc;
      }
    }
    else if (backend == ANGELO_GPUSIM_BACKEND_HIP) return -20;
  }
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_ONEAPI) {
    if (const AngeloGpuSimBackendVTable *oa = angelo_gpu_sim_oneapi_vtable()) {
      if (oa->crowd_rvo) {
        int32_t rc = oa->crowd_rvo(desc, inout_pos_xy, inout_vel_xy, goals_xy,
                                   obstacles_xyr, out_traj_xy, out_min_sep_viol);
        if (rc > 0) return rc;
        if (backend == ANGELO_GPUSIM_BACKEND_ONEAPI) return rc;
      }
    }
    else if (backend == ANGELO_GPUSIM_BACKEND_ONEAPI) return -21;
  }
  return crowd_rvo_cpu(desc, inout_pos_xy, inout_vel_xy, goals_xy, obstacles_xyr, out_traj_xy, out_min_sep_viol);
}

ANGELO_GPUSIM_API int32_t angelo_gpu_sim_geodesic_voxel_run(const AngeloGeodesicVoxelDesc *desc,
                                                            const uint8_t *solid_mask,
                                                            const int32_t *bone_seed_voxels,
                                                            const int32_t *bone_seed_offsets,
                                                            const float *vert_pos,
                                                            float *out_weights,
                                                            int32_t backend)
{
  if (!desc || !solid_mask || !bone_seed_voxels || !bone_seed_offsets || !vert_pos || !out_weights ||
      desc->grid_res < 4 || desc->grid_res > 128 || desc->num_bones < 1 || desc->num_bones > 256 ||
      desc->num_verts < 1 || desc->num_verts > 2000000 || desc->num_seeds < 0 ||
      !std::isfinite(desc->voxel_size) || desc->voxel_size <= 1e-6f)
  {
    return -1;
  }
#ifdef __APPLE__
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_METAL) {
    int32_t rc = angelo_gpu_sim_metal_geodesic_voxel(
        desc, solid_mask, bone_seed_voxels, bone_seed_offsets, vert_pos, out_weights);
    if (rc > 0) return rc;
    if (backend == ANGELO_GPUSIM_BACKEND_METAL) return rc;
  }
#endif
#ifdef ANGELO_GPUSIM_HAS_CUDA
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_CUDA) {
    int32_t rc = angelo_gpu_sim_cuda_geodesic_voxel(
        desc, solid_mask, bone_seed_voxels, bone_seed_offsets, vert_pos, out_weights);
    if (rc > 0) return rc;
    if (backend == ANGELO_GPUSIM_BACKEND_CUDA) return rc;
  }
#endif
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_HIP) {
    if (const AngeloGpuSimBackendVTable *hip = angelo_gpu_sim_hip_vtable()) {
      if (hip->geodesic_voxel) {
        int32_t rc = hip->geodesic_voxel(
            desc, solid_mask, bone_seed_voxels, bone_seed_offsets, vert_pos, out_weights);
        if (rc > 0) return rc;
        if (backend == ANGELO_GPUSIM_BACKEND_HIP) return rc;
      }
    }
    else if (backend == ANGELO_GPUSIM_BACKEND_HIP) return -20;
  }
  if (backend == ANGELO_GPUSIM_BACKEND_AUTO || backend == ANGELO_GPUSIM_BACKEND_ONEAPI) {
    if (const AngeloGpuSimBackendVTable *oa = angelo_gpu_sim_oneapi_vtable()) {
      if (oa->geodesic_voxel) {
        int32_t rc = oa->geodesic_voxel(
            desc, solid_mask, bone_seed_voxels, bone_seed_offsets, vert_pos, out_weights);
        if (rc > 0) return rc;
        if (backend == ANGELO_GPUSIM_BACKEND_ONEAPI) return rc;
      }
    }
    else if (backend == ANGELO_GPUSIM_BACKEND_ONEAPI) return -21;
  }
  return geodesic_voxel_cpu(desc, solid_mask, bone_seed_voxels, bone_seed_offsets, vert_pos, out_weights);
}

}  // extern "C"
