/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

static const char *kAngeloGpuSimMSL = R"MSL(
#include <metal_stdlib>
using namespace metal;

constant float kPi = 3.14159265358979323846f;
constant uint kHashMask = 16383u;
constant uint kMaxBucket = 32u;

inline uint idx3(int x, int y, int z, int n) {
  return uint((z * n + y) * n + x);
}

inline uint hash3(int gx, int gy, int gz) {
  return (uint(gx) * 73856093u ^ uint(gy) * 19349663u ^ uint(gz) * 83492791u) & kHashMask;
}

/* ==================== 1. SPARSE 3D SMOKE / FIRE / EXPLOSION ==================== */

struct SmokeParams {
  int n;
  int is_fire;
  float dom;
  float cell;
  float dt;
  float buoyancy;
  float vorticity;
  float fuel_rate;
  float inj;
  float er2;
  float ep0;
  float ep1;
  float ep2;
  float decay;
};

kernel void k_smoke_inject_burn(
    device float *u [[buffer(0)]],
    device float *v [[buffer(1)]],
    device float *w [[buffer(2)]],
    device float *dens [[buffer(3)]],
    device float *temp [[buffer(4)]],
    device float *fuel [[buffer(5)]],
    constant SmokeParams &P [[buffer(6)]],
    uint3 gid [[thread_position_in_grid]])
{
  int n = P.n;
  if (int(gid.x) >= n || int(gid.y) >= n || int(gid.z) >= n) return;
  uint i = idx3(int(gid.x), int(gid.y), int(gid.z), n);
  float xx = -0.5f * P.dom + (float(gid.x) + 0.5f) * P.cell;
  float yy = -0.5f * P.dom + (float(gid.y) + 0.5f) * P.cell;
  float zz = (float(gid.z) + 0.5f) * P.cell;
  float dx = xx - P.ep0, dy = yy - P.ep1, dz = zz - P.ep2;
  float d = dens[i], t = temp[i], fl = fuel[i];
  if (dx * dx + dy * dy + dz * dz <= P.er2) {
    d = clamp(d + 0.65f * P.inj, 0.0f, 2.0f);
    t = clamp(t + (P.is_fire ? 1.8f : 0.9f) * P.inj, 0.0f, 4.0f);
    if (P.is_fire) {
      fl = clamp(fl + P.fuel_rate * 0.4f * P.inj, 0.0f, 2.0f);
    }
  }
  float ui = u[i], vi = v[i], wi = w[i];
  if (P.is_fire) {
    float burn = min(fl, t > 0.2f ? 0.35f : 0.0f);
    fl -= burn;
    t += burn * 2.2f;
    d += burn * 0.35f;
    ui += dx * burn * 1.4f;
    vi += dy * burn * 1.4f;
    wi += dz * burn * 1.4f;
  }
  wi += P.dt * (P.buoyancy * t - 0.35f * d);
  u[i] = ui; v[i] = vi; w[i] = wi;
  dens[i] = d; temp[i] = t; fuel[i] = fl;
}

kernel void k_smoke_vort_curl(
    device const float *u [[buffer(0)]],
    device const float *v [[buffer(1)]],
    device const float *w [[buffer(2)]],
    device float *wx [[buffer(3)]],
    device float *wy [[buffer(4)]],
    device float *wz [[buffer(5)]],
    device float *omag [[buffer(6)]],
    constant SmokeParams &P [[buffer(7)]],
    uint3 gid [[thread_position_in_grid]])
{
  int n = P.n;
  int x = int(gid.x), y = int(gid.y), z = int(gid.z);
  if (x >= n || y >= n || z >= n) return;
  uint i = idx3(x, y, z, n);
  if (x == 0 || x == n - 1 || y == 0 || y == n - 1 || z == 0 || z == n - 1) {
    wx[i] = 0.0f; wy[i] = 0.0f; wz[i] = 0.0f; omag[i] = 1e-5f;
    return;
  }
  float inv_2c = 0.5f / max(1e-6f, P.cell);
  float cx = inv_2c * ((w[idx3(x, y + 1, z, n)] - w[idx3(x, y - 1, z, n)]) -
                       (v[idx3(x, y, z + 1, n)] - v[idx3(x, y, z - 1, n)]));
  float cy = inv_2c * ((u[idx3(x, y, z + 1, n)] - u[idx3(x, y, z - 1, n)]) -
                       (w[idx3(x + 1, y, z, n)] - w[idx3(x - 1, y, z, n)]));
  float cz = inv_2c * ((v[idx3(x + 1, y, z, n)] - v[idx3(x - 1, y, z, n)]) -
                       (u[idx3(x, y + 1, z, n)] - u[idx3(x, y - 1, z, n)]));
  wx[i] = cx; wy[i] = cy; wz[i] = cz;
  omag[i] = sqrt(cx * cx + cy * cy + cz * cz) + 1e-5f;
}

kernel void k_smoke_vort_force(
    device float *u [[buffer(0)]],
    device float *v [[buffer(1)]],
    device float *w [[buffer(2)]],
    device const float *wx [[buffer(3)]],
    device const float *wy [[buffer(4)]],
    device const float *wz [[buffer(5)]],
    device const float *omag [[buffer(6)]],
    constant SmokeParams &P [[buffer(7)]],
    uint3 gid [[thread_position_in_grid]])
{
  int n = P.n;
  int x = int(gid.x), y = int(gid.y), z = int(gid.z);
  if (x <= 0 || x >= n - 1 || y <= 0 || y >= n - 1 || z <= 0 || z >= n - 1) return;
  uint i = idx3(x, y, z, n);
  float inv_2c = 0.5f / max(1e-6f, P.cell);
  float nx = inv_2c * (omag[idx3(x + 1, y, z, n)] - omag[idx3(x - 1, y, z, n)]);
  float ny = inv_2c * (omag[idx3(x, y + 1, z, n)] - omag[idx3(x, y - 1, z, n)]);
  float nz = inv_2c * (omag[idx3(x, y, z + 1, n)] - omag[idx3(x, y, z - 1, n)]);
  float inv_l = 1.0f / (sqrt(nx * nx + ny * ny + nz * nz) + 1e-5f);
  nx *= inv_l; ny *= inv_l; nz *= inv_l;
  float sv = P.dt * P.vorticity * P.cell;
  u[i] += sv * (ny * wz[i] - nz * wy[i]);
  v[i] += sv * (nz * wx[i] - nx * wz[i]);
  w[i] += sv * (nx * wy[i] - ny * wx[i]);
}

kernel void k_smoke_div(
    device const float *u [[buffer(0)]],
    device const float *v [[buffer(1)]],
    device const float *w [[buffer(2)]],
    device float *div [[buffer(3)]],
    device float *p0 [[buffer(4)]],
    constant SmokeParams &P [[buffer(5)]],
    uint3 gid [[thread_position_in_grid]])
{
  int n = P.n;
  int x = int(gid.x), y = int(gid.y), z = int(gid.z);
  if (x >= n || y >= n || z >= n) return;
  uint i = idx3(x, y, z, n);
  p0[i] = 0.0f;
  if (x == 0 || x == n - 1 || y == 0 || y == n - 1 || z == 0 || z == n - 1) {
    div[i] = 0.0f;
    return;
  }
  div[i] = -0.5f * P.cell * (
      (u[idx3(x + 1, y, z, n)] - u[idx3(x - 1, y, z, n)]) +
      (v[idx3(x, y + 1, z, n)] - v[idx3(x, y - 1, z, n)]) +
      (w[idx3(x, y, z + 1, n)] - w[idx3(x, y, z - 1, n)]));
}

kernel void k_smoke_jacobi(
    device const float *div [[buffer(0)]],
    device const float *p_in [[buffer(1)]],
    device float *p_out [[buffer(2)]],
    constant SmokeParams &P [[buffer(3)]],
    uint3 gid [[thread_position_in_grid]])
{
  int n = P.n;
  int x = int(gid.x), y = int(gid.y), z = int(gid.z);
  if (x >= n || y >= n || z >= n) return;
  uint i = idx3(x, y, z, n);
  if (x > 0 && x < n - 1 && y > 0 && y < n - 1 && z > 0 && z < n - 1) {
    p_out[i] = (div[i] + p_in[idx3(x - 1, y, z, n)] + p_in[idx3(x + 1, y, z, n)] +
                p_in[idx3(x, y - 1, z, n)] + p_in[idx3(x, y + 1, z, n)] +
                p_in[idx3(x, y, z - 1, n)] + p_in[idx3(x, y, z + 1, n)]) * (1.0f / 6.0f);
  } else {
    int cx = clamp(x, 1, max(1, n - 2));
    int cy = clamp(y, 1, max(1, n - 2));
    int cz = clamp(z, 1, max(1, n - 2));
    p_out[i] = p_in[idx3(cx, cy, cz, n)];
  }
}

kernel void k_smoke_grad_sub(
    device float *u [[buffer(0)]],
    device float *v [[buffer(1)]],
    device float *w [[buffer(2)]],
    device const float *p [[buffer(3)]],
    constant SmokeParams &P [[buffer(4)]],
    uint3 gid [[thread_position_in_grid]])
{
  int n = P.n;
  int x = int(gid.x), y = int(gid.y), z = int(gid.z);
  if (x >= n || y >= n || z >= n) return;
  uint i = idx3(x, y, z, n);
  if (x > 0 && x < n - 1 && y > 0 && y < n - 1 && z > 0 && z < n - 1) {
    float inv_2c = 0.5f / max(1e-6f, P.cell);
    u[i] -= inv_2c * (p[idx3(x + 1, y, z, n)] - p[idx3(x - 1, y, z, n)]);
    v[i] -= inv_2c * (p[idx3(x, y + 1, z, n)] - p[idx3(x, y - 1, z, n)]);
    w[i] -= inv_2c * (p[idx3(x, y, z + 1, n)] - p[idx3(x, y, z - 1, n)]);
  } else {
    u[i] = 0.0f; v[i] = 0.0f; w[i] = 0.0f;
  }
}

kernel void k_smoke_advect(
    device const float *src [[buffer(0)]],
    device const float *u [[buffer(1)]],
    device const float *v [[buffer(2)]],
    device const float *w [[buffer(3)]],
    device float *dst [[buffer(4)]],
    constant SmokeParams &P [[buffer(5)]],
    uint3 gid [[thread_position_in_grid]])
{
  int n = P.n;
  int x = int(gid.x), y = int(gid.y), z = int(gid.z);
  if (x >= n || y >= n || z >= n) return;
  uint i = idx3(x, y, z, n);
  float inv_c = P.dt / max(1e-6f, P.cell);
  float fmax = float(n - 1);
  float sx = clamp(float(x) - inv_c * u[i], 0.0f, fmax);
  float sy = clamp(float(y) - inv_c * v[i], 0.0f, fmax);
  float sz = clamp(float(z) - inv_c * w[i], 0.0f, fmax);
  int x0 = min(int(sx), max(0, n - 2));
  int y0 = min(int(sy), max(0, n - 2));
  int z0 = min(int(sz), max(0, n - 2));
  int x1 = min(x0 + 1, n - 1);
  int y1 = min(y0 + 1, n - 1);
  int z1 = min(z0 + 1, n - 1);
  float tx = sx - float(x0), ty = sy - float(y0), tz = sz - float(z0);
  float c00 = src[idx3(x0, y0, z0, n)] * (1.0f - tx) + src[idx3(x1, y0, z0, n)] * tx;
  float c10 = src[idx3(x0, y1, z0, n)] * (1.0f - tx) + src[idx3(x1, y1, z0, n)] * tx;
  float c01 = src[idx3(x0, y0, z1, n)] * (1.0f - tx) + src[idx3(x1, y0, z1, n)] * tx;
  float c11 = src[idx3(x0, y1, z1, n)] * (1.0f - tx) + src[idx3(x1, y1, z1, n)] * tx;
  float c0 = c00 * (1.0f - ty) + c10 * ty;
  float c1 = c01 * (1.0f - ty) + c11 * ty;
  dst[i] = (c0 * (1.0f - tz) + c1 * tz) * P.decay;
}

/* ==================== 2. PBF / SPH LIQUID SOLVER ==================== */

struct LiquidParams {
  int np;
  int num_tris;
  float dt;
  float inv_dt;
  float h;
  float h2;
  float inv_h;
  float mass;
  float rest_density;
  float m_over_rho;
  float poly6_c;
  float spiky_c;
  float v_scale;
  float dmin0, dmin1, dmin2;
  float dmax0, dmax1, dmax2;
};

inline void closest_point_tri_msl(float3 p, float3 a, float3 b, float3 c, thread float3 &q, thread float3 &nrm) {
  float3 ab = b - a, ac = c - a, ap = p - a;
  float3 cn = cross(ab, ac);
  float nl = length(cn);
  nrm = (nl > 1e-8f) ? (cn / nl) : float3(0.0f, 0.0f, 1.0f);
  float d1 = dot(ab, ap), d2 = dot(ac, ap);
  if (d1 <= 0.0f && d2 <= 0.0f) { q = a; return; }
  float3 bp = p - b;
  float d3 = dot(ab, bp), d4 = dot(ac, bp);
  if (d3 >= 0.0f && d4 <= d3) { q = b; return; }
  float vc = d1 * d4 - d3 * d2;
  if (vc <= 0.0f && d1 >= 0.0f && d3 <= 0.0f) { q = a + (d1 / max(1e-8f, d1 - d3)) * ab; return; }
  float3 cp = p - c;
  float d5 = dot(ab, cp), d6 = dot(ac, cp);
  if (d6 >= 0.0f && d5 <= d6) { q = c; return; }
  float vb = d5 * d2 - d1 * d6;
  if (vb <= 0.0f && d2 >= 0.0f && d6 <= 0.0f) { q = a + (d2 / max(1e-8f, d2 - d6)) * ac; return; }
  float va = d3 * d6 - d5 * d4;
  if (va <= 0.0f && (d4 - d3) >= 0.0f && (d5 - d6) >= 0.0f) {
    q = b + ((d4 - d3) / max(1e-8f, (d4 - d3) + (d5 - d6))) * (c - b);
    return;
  }
  float denom = 1.0f / max(1e-8f, va + vb + vc);
  q = a + ab * (vb * denom) + ac * (vc * denom);
}

kernel void k_pbf_clear_hash(device atomic_uint *counts [[buffer(0)]], uint gid [[thread_position_in_grid]]) {
  if (gid < 16384u) {
    atomic_store_explicit(&counts[gid], 0u, memory_order_relaxed);
  }
}

kernel void k_pbf_predict_hash(
    device const float *pos [[buffer(0)]],
    device float *vel [[buffer(1)]],
    device float *pred [[buffer(2)]],
    device atomic_uint *counts [[buffer(3)]],
    device int *items [[buffer(4)]],
    constant LiquidParams &P [[buffer(5)]],
    uint gid [[thread_position_in_grid]])
{
  int i = int(gid);
  if (i >= P.np) return;
  float vx = vel[i * 3 + 0];
  float vy = vel[i * 3 + 1];
  float vz = vel[i * 3 + 2] - 9.81f * P.dt;
  vel[i * 3 + 2] = vz;
  float px = pos[i * 3 + 0] + vx * P.dt;
  float py = pos[i * 3 + 1] + vy * P.dt;
  float pz = pos[i * 3 + 2] + vz * P.dt;
  pred[i * 3 + 0] = px; pred[i * 3 + 1] = py; pred[i * 3 + 2] = pz;
  uint slot = hash3(int(floor(px * P.inv_h)), int(floor(py * P.inv_h)), int(floor(pz * P.inv_h)));
  uint c = atomic_fetch_add_explicit(&counts[slot], 1u, memory_order_relaxed);
  if (c < kMaxBucket) {
    items[slot * kMaxBucket + c] = i;
  }
}

kernel void k_pbf_density_lambda(
    device const float *pred [[buffer(0)]],
    device const uint *counts [[buffer(1)]],
    device const int *items [[buffer(2)]],
    device float *lam [[buffer(3)]],
    constant LiquidParams &P [[buffer(4)]],
    uint gid [[thread_position_in_grid]])
{
  int i = int(gid);
  if (i >= P.np) return;
  float3 pi = float3(pred[i * 3 + 0], pred[i * 3 + 1], pred[i * 3 + 2]);
  int gx = int(floor(pi.x * P.inv_h));
  int gy = int(floor(pi.y * P.inv_h));
  int gz = int(floor(pi.z * P.inv_h));
  float rho = 0.0f;
  float3 gi = float3(0.0f);
  float sum_g2 = 0.0f;
  for (int dz = -1; dz <= 1; ++dz) {
    for (int dy = -1; dy <= 1; ++dy) {
      for (int dx = -1; dx <= 1; ++dx) {
        uint slot = hash3(gx + dx, gy + dy, gz + dz);
        uint cnt = min(counts[slot], kMaxBucket);
        for (uint k = 0u; k < cnt; ++k) {
          int j = items[slot * kMaxBucket + k];
          float3 r = pi - float3(pred[j * 3 + 0], pred[j * 3 + 1], pred[j * 3 + 2]);
          float r2 = dot(r, r);
          if (r2 < P.h2) {
            float df = P.h2 - r2;
            rho += P.mass * P.poly6_c * df * df * df;
            if (r2 > 1e-12f) {
              float dist = sqrt(r2);
              float hr = P.h - dist;
              float3 gj = (P.spiky_c * (hr * hr / dist) * P.m_over_rho) * r;
              gi += gj;
              sum_g2 += dot(gj, gj);
            }
          }
        }
      }
    }
  }
  float ci = max(0.0f, rho / P.rest_density - 1.0f);
  lam[i] = (ci > 0.0f) ? (-ci / (dot(gi, gi) + sum_g2 + 1e-3f)) : 0.0f;
}

kernel void k_pbf_delta_collide(
    device const float *pred_in [[buffer(0)]],
    device float *pred_out [[buffer(1)]],
    device const float *lam [[buffer(2)]],
    device const uint *counts [[buffer(3)]],
    device const int *items [[buffer(4)]],
    device const float *tris [[buffer(5)]],
    device atomic_uint *col_hits [[buffer(6)]],
    constant LiquidParams &P [[buffer(7)]],
    uint gid [[thread_position_in_grid]])
{
  int i = int(gid);
  if (i >= P.np) return;
  float3 pi = float3(pred_in[i * 3 + 0], pred_in[i * 3 + 1], pred_in[i * 3 + 2]);
  int gx = int(floor(pi.x * P.inv_h));
  int gy = int(floor(pi.y * P.inv_h));
  int gz = int(floor(pi.z * P.inv_h));
  float3 dp = float3(0.0f);
  float li = lam[i];
  for (int dz = -1; dz <= 1; ++dz) {
    for (int dy = -1; dy <= 1; ++dy) {
      for (int dx = -1; dx <= 1; ++dx) {
        uint slot = hash3(gx + dx, gy + dy, gz + dz);
        uint cnt = min(counts[slot], kMaxBucket);
        for (uint k = 0u; k < cnt; ++k) {
          int j = items[slot * kMaxBucket + k];
          float3 r = pi - float3(pred_in[j * 3 + 0], pred_in[j * 3 + 1], pred_in[j * 3 + 2]);
          float r2 = dot(r, r);
          if (r2 > 1e-12f && r2 < P.h2) {
            float dist = sqrt(r2);
            float hr = P.h - dist;
            dp += (P.m_over_rho * (li + lam[j]) * P.spiky_c * (hr * hr / dist)) * r;
          }
        }
      }
    }
  }
  float lim = 0.35f * P.h;
  float3 pcur = pi + clamp(dp, float3(-lim), float3(lim));
  if (P.num_tris > 0) {
    float best_d2 = (P.h * 1.2f) * (P.h * 1.2f);
    float3 best_q = float3(0.0f);
    float3 best_n = float3(0.0f, 0.0f, 1.0f);
    bool hit = false;
    for (int t = 0; t < P.num_tris; ++t) {
      int o = t * 9;
      float3 a = float3(tris[o + 0], tris[o + 1], tris[o + 2]);
      float3 b = float3(tris[o + 3], tris[o + 4], tris[o + 5]);
      float3 c = float3(tris[o + 6], tris[o + 7], tris[o + 8]);
      float3 q, nrm;
      closest_point_tri_msl(pcur, a, b, c, q, nrm);
      float3 diff = pcur - q;
      float d2 = dot(diff, diff);
      if (d2 < best_d2) {
        best_d2 = d2; best_q = q; best_n = nrm; hit = true;
      }
    }
    if (hit) {
      float sd = dot(pcur - best_q, best_n);
      if (sd < P.h * 0.45f) {
        pcur = best_q + best_n * (P.h * 0.48f);
        atomic_fetch_add_explicit(&col_hits[0], 1u, memory_order_relaxed);
      }
    }
  }
  pcur = clamp(pcur, float3(P.dmin0, P.dmin1, P.dmin2), float3(P.dmax0, P.dmax1, P.dmax2));
  pred_out[i * 3 + 0] = pcur.x;
  pred_out[i * 3 + 1] = pcur.y;
  pred_out[i * 3 + 2] = pcur.z;
}

kernel void k_pbf_vel_update(
    device const float *pos [[buffer(0)]],
    device const float *pred [[buffer(1)]],
    device float *vel [[buffer(2)]],
    constant LiquidParams &P [[buffer(3)]],
    uint gid [[thread_position_in_grid]])
{
  int i = int(gid);
  if (i >= P.np) return;
  vel[i * 3 + 0] = (pred[i * 3 + 0] - pos[i * 3 + 0]) * P.inv_dt;
  vel[i * 3 + 1] = (pred[i * 3 + 1] - pos[i * 3 + 1]) * P.inv_dt;
  vel[i * 3 + 2] = (pred[i * 3 + 2] - pos[i * 3 + 2]) * P.inv_dt;
}

kernel void k_pbf_xsph(
    device const float *pred [[buffer(0)]],
    device const float *vel_in [[buffer(1)]],
    device float *vel_out [[buffer(2)]],
    device float *pos_out [[buffer(3)]],
    device const uint *counts [[buffer(4)]],
    device const int *items [[buffer(5)]],
    constant LiquidParams &P [[buffer(6)]],
    uint gid [[thread_position_in_grid]])
{
  int i = int(gid);
  if (i >= P.np) return;
  float3 pi = float3(pred[i * 3 + 0], pred[i * 3 + 1], pred[i * 3 + 2]);
  float3 vi = float3(vel_in[i * 3 + 0], vel_in[i * 3 + 1], vel_in[i * 3 + 2]);
  float3 dv = float3(0.0f);
  if (P.v_scale > 1e-8f) {
    int gx = int(floor(pi.x * P.inv_h));
    int gy = int(floor(pi.y * P.inv_h));
    int gz = int(floor(pi.z * P.inv_h));
    for (int dz = -1; dz <= 1; ++dz) {
      for (int dy = -1; dy <= 1; ++dy) {
        for (int dx = -1; dx <= 1; ++dx) {
          uint slot = hash3(gx + dx, gy + dy, gz + dz);
          uint cnt = min(counts[slot], kMaxBucket);
          for (uint k = 0u; k < cnt; ++k) {
            int j = items[slot * kMaxBucket + k];
            float3 r = pi - float3(pred[j * 3 + 0], pred[j * 3 + 1], pred[j * 3 + 2]);
            float r2 = dot(r, r);
            if (r2 > 1e-12f && r2 < P.h2) {
              float df = P.h2 - r2;
              float wij = P.poly6_c * df * df * df;
              float3 vj = float3(vel_in[j * 3 + 0], vel_in[j * 3 + 1], vel_in[j * 3 + 2]);
              dv += (vj - vi) * wij;
            }
          }
        }
      }
    }
  }
  float3 vf = vi + P.v_scale * dv;
  vel_out[i * 3 + 0] = vf.x; vel_out[i * 3 + 1] = vf.y; vel_out[i * 3 + 2] = vf.z;
  pos_out[i * 3 + 0] = pi.x; pos_out[i * 3 + 1] = pi.y; pos_out[i * 3 + 2] = pi.z;
}

/* ==================== 3. HYDRAULIC & THERMAL TERRAIN EROSION ==================== */

struct ErosionParams {
  int n;
  float cell_m;
  float inv_cell;
  float dt;
  float pipe_k;
  float rain_rate;
  float evap_mul;
  float talus_dz;
  float cliff_den;
  float ks;
  float kd;
  float kc;
};

kernel void k_ero_rain_flux(
    device const float *h [[buffer(0)]],
    device float *water [[buffer(1)]],
    device float *fl [[buffer(2)]],
    device float *fr [[buffer(3)]],
    device float *ft [[buffer(4)]],
    device float *fb [[buffer(5)]],
    constant ErosionParams &P [[buffer(6)]],
    uint2 gid [[thread_position_in_grid]])
{
  int n = P.n;
  int x = int(gid.x), y = int(gid.y);
  if (x >= n || y >= n) return;
  int i = y * n + x;
  float wc = water[i] + P.rain_rate;
  float sc = h[i] + wc;
  float wl = (x > 0) ? (water[i - 1] + P.rain_rate) : 0.0f;
  float wr = (x + 1 < n) ? (water[i + 1] + P.rain_rate) : 0.0f;
  float wt = (y > 0) ? (water[i - n] + P.rain_rate) : 0.0f;
  float wb = (y + 1 < n) ? (water[i + n] + P.rain_rate) : 0.0f;
  float dhl = (x > 0) ? (sc - (h[i - 1] + wl)) : 0.0f;
  float dhr = (x + 1 < n) ? (sc - (h[i + 1] + wr)) : 0.0f;
  float dht = (y > 0) ? (sc - (h[i - n] + wt)) : 0.0f;
  float dhb = (y + 1 < n) ? (sc - (h[i + n] + wb)) : 0.0f;
  float nl = max(0.0f, fl[i] + P.pipe_k * dhl);
  float nr = max(0.0f, fr[i] + P.pipe_k * dhr);
  float nt = max(0.0f, ft[i] + P.pipe_k * dht);
  float nb = max(0.0f, fb[i] + P.pipe_k * dhb);
  float osum = nl + nr + nt + nb;
  float k = (osum > 1e-6f) ? min(1.0f, wc / (osum * P.dt + 1e-6f)) : 0.0f;
  fl[i] = nl * k; fr[i] = nr * k; ft[i] = nt * k; fb[i] = nb * k;
}

kernel void k_ero_water_erode(
    device const float *h [[buffer(0)]],
    device float *h2 [[buffer(1)]],
    device const float *water [[buffer(2)]],
    device float *water2 [[buffer(3)]],
    device const float *sed [[buffer(4)]],
    device float *sed_tmp [[buffer(5)]],
    device const float *fl [[buffer(6)]],
    device const float *fr [[buffer(7)]],
    device const float *ft [[buffer(8)]],
    device const float *fb [[buffer(9)]],
    device float *vx [[buffer(10)]],
    device float *vy [[buffer(11)]],
    device float *flow_acc [[buffer(12)]],
    device float *dep_acc [[buffer(13)]],
    constant ErosionParams &P [[buffer(14)]],
    uint2 gid [[thread_position_in_grid]])
{
  int n = P.n;
  int x = int(gid.x), y = int(gid.y);
  if (x >= n || y >= n) return;
  int i = y * n + x;
  float wc = water[i] + P.rain_rate;
  float inl = (x > 0) ? fr[i - 1] : 0.0f;
  float inr = (x + 1 < n) ? fl[i + 1] : 0.0f;
  float int_ = (y > 0) ? fb[i - n] : 0.0f;
  float inb = (y + 1 < n) ? ft[i + n] : 0.0f;
  float w_new = max(0.0f, wc + P.dt * ((inl + inr + int_ + inb) - (fl[i] + fr[i] + ft[i] + fb[i])));
  float vxi = 0.5f * (inl - fl[i] + fr[i] - inr);
  float vyi = 0.5f * (int_ - ft[i] + fb[i] - inb);
  float spd = sqrt(vxi * vxi + vyi * vyi);
  vx[i] = vxi; vy[i] = vyi;
  flow_acc[i] += spd;
  float gx = (x == 0) ? (h[i + 1] - h[i]) * P.inv_cell :
             (x == n - 1) ? (h[i] - h[i - 1]) * P.inv_cell : 0.5f * (h[i + 1] - h[i - 1]) * P.inv_cell;
  float gy = (y == 0) ? (h[i + n] - h[i]) * P.inv_cell :
             (y == n - 1) ? (h[i] - h[i - n]) * P.inv_cell : 0.5f * (h[i + n] - h[i - n]) * P.inv_cell;
  float slope = clamp(sqrt(gx * gx + gy * gy), 0.04f, 4.0f);
  float cap = P.kc * slope * spd;
  float er = (cap > sed[i]) ? min(P.ks * (cap - sed[i]), h[i] * 0.25f) : 0.0f;
  float dep = (cap <= sed[i]) ? P.kd * (sed[i] - cap) : 0.0f;
  h2[i] = h[i] - er + dep;
  sed_tmp[i] = max(0.0f, sed[i] + er - dep);
  dep_acc[i] += dep;
  water2[i] = w_new * P.evap_mul;
}

kernel void k_ero_advect_sed(
    device const float *sed_tmp [[buffer(0)]],
    device const float *vx [[buffer(1)]],
    device const float *vy [[buffer(2)]],
    device float *sed_out [[buffer(3)]],
    constant ErosionParams &P [[buffer(4)]],
    uint2 gid [[thread_position_in_grid]])
{
  int n = P.n;
  int x = int(gid.x), y = int(gid.y);
  if (x >= n || y >= n) return;
  int i = y * n + x;
  float adv_c = P.dt * P.inv_cell;
  float sx = clamp(float(x) - adv_c * vx[i], 0.0f, float(n - 1));
  float sy = clamp(float(y) - adv_c * vy[i], 0.0f, float(n - 1));
  int x0 = min(int(sx), max(0, n - 2));
  int y0 = min(int(sy), max(0, n - 2));
  int x1 = min(x0 + 1, n - 1), y1 = min(y0 + 1, n - 1);
  float tx = sx - float(x0), ty = sy - float(y0);
  float top = sed_tmp[y0 * n + x0] * (1.0f - tx) + sed_tmp[y0 * n + x1] * tx;
  float bot = sed_tmp[y1 * n + x0] * (1.0f - tx) + sed_tmp[y1 * n + x1] * tx;
  sed_out[i] = top * (1.0f - ty) + bot * ty;
}

kernel void k_ero_thermal_step(
    device const float *h [[buffer(0)]],
    device float *h2 [[buffer(1)]],
    constant ErosionParams &P [[buffer(2)]],
    uint2 gid [[thread_position_in_grid]])
{
  int n = P.n;
  int x = int(gid.x), y = int(gid.y);
  if (x >= n || y >= n) return;
  int i = y * n + x;
  float hc = h[i], delta = 0.0f;
  if (x > 0)     { float hn = h[i - 1]; delta += (max(0.0f, (hn - hc) - P.talus_dz) - max(0.0f, (hc - hn) - P.talus_dz)) * 0.12f; }
  if (x + 1 < n) { float hn = h[i + 1]; delta += (max(0.0f, (hn - hc) - P.talus_dz) - max(0.0f, (hc - hn) - P.talus_dz)) * 0.12f; }
  if (y > 0)     { float hn = h[i - n]; delta += (max(0.0f, (hn - hc) - P.talus_dz) - max(0.0f, (hc - hn) - P.talus_dz)) * 0.12f; }
  if (y + 1 < n) { float hn = h[i + n]; delta += (max(0.0f, (hn - hc) - P.talus_dz) - max(0.0f, (hc - hn) - P.talus_dz)) * 0.12f; }
  h2[i] = hc + delta;
}

kernel void k_ero_cliff(
    device const float *h [[buffer(0)]],
    device float *cliff [[buffer(1)]],
    constant ErosionParams &P [[buffer(2)]],
    uint2 gid [[thread_position_in_grid]])
{
  int n = P.n;
  int x = int(gid.x), y = int(gid.y);
  if (x >= n || y >= n) return;
  int i = y * n + x;
  float gx = (x == 0) ? (h[i + 1] - h[i]) * P.inv_cell :
             (x == n - 1) ? (h[i] - h[i - 1]) * P.inv_cell : 0.5f * (h[i + 1] - h[i - 1]) * P.inv_cell;
  float gy = (y == 0) ? (h[i + n] - h[i]) * P.inv_cell :
             (y == n - 1) ? (h[i] - h[i - n]) * P.inv_cell : 0.5f * (h[i + n] - h[i - n]) * P.inv_cell;
  cliff[i] = clamp(sqrt(gx * gx + gy * gy) / P.cliff_den, 0.0f, 1.0f);
}

/* ==================== 4. SEAMLESS 4D-TORUS PROCEDURAL TEXTURES ==================== */

struct ProcTexParams {
  int pattern_id;
  int res;
  int voronoi_count;
  float scale;
  float detail;
  float ph1;
  float ph2;
};

inline float torus_noise_msl(float u, float v, float freq, float phase) {
  float a = u * 2.0f * kPi * freq;
  float b = v * 2.0f * kPi * freq;
  return 0.5f + 0.25f * sin(a + phase) * cos(b - phase) + 0.25f * cos(a * 2.0f - b + phase * 1.7f);
}

kernel void k_proctex_pattern(
    device float *out_alb [[buffer(0)]],
    device float *out_h [[buffer(1)]],
    device float *out_rgh [[buffer(2)]],
    device const float *vpts [[buffer(3)]],
    constant ProcTexParams &P [[buffer(4)]],
    uint2 gid [[thread_position_in_grid]])
{
  int res = P.res;
  int x = int(gid.x), y = int(gid.y);
  if (x >= res || y >= res) return;
  float inv_r = 1.0f / float(res);
  float uu = float(x) * inv_r, vv = float(y) * inv_r;
  float f1 = max(1.0f, round(P.scale));
  float f2 = max(2.0f, round(P.scale * 2.0f));
  float n1 = torus_noise_msl(uu, vv, f1, P.ph1);
  float n2 = torus_noise_msl(uu, vv, f2, P.ph2);
  float h = 0.5f, r = 0.5f, g = 0.5f, b = 0.5f;
  if (P.pattern_id == 0) {
    float rows = max(2.0f, round(P.scale));
    float cols = max(2.0f, round(P.scale * 0.5f));
    float ub = fract(uu * cols + 0.5f * floor(vv * rows));
    float vb = fract(vv * rows);
    float mortar = clamp(min(min(ub, 1.0f - ub), min(vb, 1.0f - vb)) / 0.08f, 0.0f, 1.0f);
    h = clamp(0.15f + 0.78f * mortar + 0.07f * P.detail * n2, 0.0f, 1.0f);
    r = 0.22f + 0.45f * mortar; g = 0.20f + 0.14f * mortar; b = 0.19f + 0.08f * mortar;
  } else if (P.pattern_id == 1) {
    float k = max(2.0f, round(P.scale * 2.0f));
    float warp = 0.5f + 0.5f * sin(uu * 2.0f * kPi * k);
    float weft = 0.5f + 0.5f * sin(vv * 2.0f * kPi * k);
    int chk = (int(floor(uu * k)) + int(floor(vv * k))) & 1;
    h = clamp(chk ? warp : weft, 0.0f, 1.0f);
    r = 0.22f + 0.25f * h; g = 0.30f + 0.25f * h; b = 0.48f + 0.22f * h;
  } else if (P.pattern_id == 2) {
    h = clamp(0.3f + 0.6f * (0.5f + 0.5f * sin((uu * round(P.scale) + 0.18f * n1) * 2.0f * kPi)) + 0.1f * P.detail * n2, 0.0f, 1.0f);
    r = 0.32f + 0.34f * h; g = 0.19f + 0.20f * h; b = 0.10f + 0.10f * h;
  } else if (P.pattern_id == 3) {
    float k = max(2.0f, round(P.scale));
    float gx = uu * k, gy = vv * k;
    float gxs = fract(gx + 0.5f * floor(gy)) - 0.5f;
    float gys = fract(gy) - 0.5f;
    h = clamp(1.0f - sqrt(gxs * gxs + gys * gys) * 2.1f + 0.08f * P.detail * n2, 0.0f, 1.0f);
    r = 0.16f + 0.22f * h; g = 0.42f + 0.30f * h; b = 0.48f + 0.28f * h;
  } else if (P.pattern_id == 4 && P.voronoi_count > 0) {
    float k = max(2.0f, round(P.scale));
    float gx = uu * k, gy = vv * k;
    float d1 = 1e9f, d2 = 1e9f;
    for (int vi = 0; vi < P.voronoi_count; ++vi) {
      float dx = fabs(gx - vpts[vi * 2 + 0]);
      float dy = fabs(gy - vpts[vi * 2 + 1]);
      dx = min(dx, k - dx);
      dy = min(dy, k - dy);
      float dist = sqrt(dx * dx + dy * dy);
      if (dist < d1) { d2 = d1; d1 = dist; }
      else if (dist < d2) { d2 = dist; }
    }
    float gap = clamp((d2 - d1) / 0.14f, 0.0f, 1.0f);
    float dome = 0.55f + 0.45f * clamp(1.0f - d1 * 1.15f, 0.0f, 1.0f);
    h = clamp(0.12f + 0.72f * gap * dome + 0.10f * P.detail * n2, 0.0f, 1.0f);
    r = 0.30f + 0.28f * h; g = 0.29f + 0.26f * h; b = 0.27f + 0.24f * h;
  } else {
    h = clamp(0.65f * n1 + 0.35f * P.detail * n2, 0.0f, 1.0f);
    r = 0.35f + 0.28f * h; g = 0.34f + 0.27f * h; b = 0.33f + 0.25f * h;
  }
  int idx = y * res + x;
  out_h[idx] = h;
  out_rgh[idx] = clamp(0.85f - 0.55f * h, 0.12f, 0.95f);
  out_alb[idx * 3 + 0] = r; out_alb[idx * 3 + 1] = g; out_alb[idx * 3 + 2] = b;
}

kernel void k_proctex_normal(
    device const float *h [[buffer(0)]],
    device float *out_nrm [[buffer(1)]],
    constant ProcTexParams &P [[buffer(2)]],
    uint2 gid [[thread_position_in_grid]])
{
  int res = P.res;
  int x = int(gid.x), y = int(gid.y);
  if (x >= res || y >= res) return;
  int xm = (x + res - 1) % res, xp = (x + 1) % res;
  int ym = (y + res - 1) % res, yp = (y + 1) % res;
  float dhx = (h[y * res + xp] - h[y * res + xm]) * 2.4f;
  float dhy = (h[yp * res + x] - h[ym * res + x]) * 2.4f;
  float inv_l = 1.0f / sqrt(dhx * dhx + dhy * dhy + 1.0f);
  int idx = (y * res + x) * 3;
  out_nrm[idx + 0] = 0.5f * (-dhx * inv_l) + 0.5f;
  out_nrm[idx + 1] = 0.5f * (-dhy * inv_l) + 0.5f;
  out_nrm[idx + 2] = 0.5f * inv_l + 0.5f;
}

/* ==================== 5. MLS-MPM CONTINUUM SOLVER (SNOW/SAND/MUD/VISCOUS/ELASTIC) ==================== */

struct MpmParams {
  int np, n, material_id, pad0;
  float dx, inv_dx, dt, p_vol, p_mass, mu0, lam0, hardening;
  float dp_alpha, yield_stress, bound_fric, domain_size;
  float dmin0, dmin1, dmin2, pad1;
  float g0, g1, g2, pad2;
};

inline void atomic_add_f32(device atomic_uint *addr, float val) {
  if (val == 0.0f) return;
#if __METAL_VERSION__ >= 300
  atomic_fetch_add_explicit((device atomic_float *)addr, val, memory_order_relaxed);
#else
  uint expected = atomic_load_explicit(addr, memory_order_relaxed);
  while (true) {
    float sum = as_type<float>(expected) + val;
    if (atomic_compare_exchange_weak_explicit(addr, &expected, as_type<uint>(sum),
                                              memory_order_relaxed, memory_order_relaxed)) {
      break;
    }
  }
#endif
}

inline void mpm_svd3x3(const thread float F[9], thread float U[9], thread float sig[3], thread float V[9]) {
  float S[9];
  for (int r = 0; r < 3; ++r)
    for (int c = 0; c < 3; ++c)
      S[r * 3 + c] = F[0 * 3 + r] * F[0 * 3 + c] + F[1 * 3 + r] * F[1 * 3 + c] + F[2 * 3 + r] * F[2 * 3 + c];
  for (int k = 0; k < 9; ++k) V[k] = (k % 4 == 0) ? 1.0f : 0.0f;
  const int p0[3] = {0, 0, 1}, q0[3] = {1, 2, 2};
  for (int sw = 0; sw < 6; ++sw) {
    for (int pi = 0; pi < 3; ++pi) {
      int p = p0[pi], q = q0[pi];
      float spq = S[p * 3 + q];
      if (abs(spq) < 1e-10f) continue;
      float tau = (S[q * 3 + q] - S[p * 3 + p]) / (2.0f * spq);
      float t = (tau >= 0.0f) ? (1.0f / (tau + sqrt(1.0f + tau * tau)))
                              : (-1.0f / (-tau + sqrt(1.0f + tau * tau)));
      float cs = 1.0f / sqrt(1.0f + t * t), sn = t * cs;
      float spp = S[p * 3 + p], sqq = S[q * 3 + q];
      S[p * 3 + p] = cs * cs * spp - 2.0f * sn * cs * spq + sn * sn * sqq;
      S[q * 3 + q] = sn * sn * spp + 2.0f * sn * cs * spq + cs * cs * sqq;
      S[p * 3 + q] = S[q * 3 + p] = 0.0f;
      int k = 3 - p - q;
      float spk = S[p * 3 + k], sqk = S[q * 3 + k];
      S[p * 3 + k] = S[k * 3 + p] = cs * spk - sn * sqk;
      S[q * 3 + k] = S[k * 3 + q] = sn * spk + cs * sqk;
      for (int r = 0; r < 3; ++r) {
        float vp = V[r * 3 + p], vq = V[r * 3 + q];
        V[r * 3 + p] = cs * vp - sn * vq;
        V[r * 3 + q] = sn * vp + cs * vq;
      }
    }
  }
  float detV = V[0]*(V[4]*V[8]-V[5]*V[7]) - V[1]*(V[3]*V[8]-V[5]*V[6]) + V[2]*(V[3]*V[7]-V[4]*V[6]);
  if (detV < 0.0f) { V[2] = -V[2]; V[5] = -V[5]; V[8] = -V[8]; }
  float FV[9];
  for (int r = 0; r < 3; ++r)
    for (int c = 0; c < 3; ++c)
      FV[r * 3 + c] = F[r * 3 + 0] * V[0 * 3 + c] + F[r * 3 + 1] * V[1 * 3 + c] + F[r * 3 + 2] * V[2 * 3 + c];
  for (int c = 0; c < 3; ++c)
    sig[c] = sqrt(max(1e-10f, FV[0 * 3 + c]*FV[0 * 3 + c] + FV[1 * 3 + c]*FV[1 * 3 + c] + FV[2 * 3 + c]*FV[2 * 3 + c]));
  /* Sort singular values descending (preserving det(V) = +1) so U[:,0], U[:,1] use largest modes */
  const int sp[3][2] = {{0, 1}, {1, 2}, {0, 1}};
  for (int k = 0; k < 3; ++k) {
    int a = sp[k][0], b = sp[k][1];
    if (sig[a] < sig[b]) {
      float ts = sig[a]; sig[a] = sig[b]; sig[b] = ts;
      for (int r = 0; r < 3; ++r) {
        float tv = V[r * 3 + a]; V[r * 3 + a] = V[r * 3 + b]; V[r * 3 + b] = -tv;
        float tf = FV[r * 3 + a]; FV[r * 3 + a] = FV[r * 3 + b]; FV[r * 3 + b] = -tf;
      }
    }
  }
  if (sig[0] <= 1e-5f) {
    U[0] = 1.0f; U[1] = 0.0f; U[2] = 0.0f;
    U[3] = 0.0f; U[4] = 1.0f; U[5] = 0.0f;
    U[6] = 0.0f; U[7] = 0.0f; U[8] = 1.0f;
  } else {
    float inv0 = 1.0f / sig[0];
    U[0] = FV[0] * inv0; U[3] = FV[3] * inv0; U[6] = FV[6] * inv0;
    float inv1 = 1.0f / max(1e-5f, sig[1]);
    U[1] = FV[1] * inv1; U[4] = FV[4] * inv1; U[7] = FV[7] * inv1;
    float d01 = U[0]*U[1] + U[3]*U[4] + U[6]*U[7];
    U[1] -= d01 * U[0]; U[4] -= d01 * U[3]; U[7] -= d01 * U[6];
    float n1 = sqrt(U[1]*U[1] + U[4]*U[4] + U[7]*U[7]);
    if (n1 > 1e-6f) { U[1] /= n1; U[4] /= n1; U[7] /= n1; }
    else {
      float ax = (abs(U[0]) < 0.9f) ? 1.0f : 0.0f, ay = 1.0f - ax;
      U[1] = -U[6] * ay; U[4] = U[6] * ax; U[7] = U[0] * ay - U[3] * ax;
      float nn = sqrt(U[1]*U[1] + U[4]*U[4] + U[7]*U[7]);
      if (nn > 1e-6f) { U[1] /= nn; U[4] /= nn; U[7] /= nn; }
    }
    U[2] = U[3]*U[7] - U[6]*U[4];
    U[5] = U[6]*U[1] - U[0]*U[7];
    U[8] = U[0]*U[4] - U[3]*U[1];
  }
  float detF = F[0]*(F[4]*F[8]-F[5]*F[7]) - F[1]*(F[3]*F[8]-F[5]*F[6]) + F[2]*(F[3]*F[7]-F[4]*F[6]);
  if (detF < 0.0f) sig[2] = -sig[2];
}

kernel void k_mpm_clear_grid(
    device uint *gm [[buffer(0)]],
    device uint *gv [[buffer(1)]],
    constant MpmParams &P [[buffer(2)]],
    uint gid [[thread_position_in_grid]])
{
  int n3 = P.n * P.n * P.n;
  int i = int(gid);
  if (i >= n3) return;
  gm[i] = 0u;
  gv[i * 3 + 0] = 0u;
  gv[i * 3 + 1] = 0u;
  gv[i * 3 + 2] = 0u;
}

kernel void k_mpm_p2g(
    device const float *pos [[buffer(0)]],
    device const float *vel [[buffer(1)]],
    device float *Fbuf [[buffer(2)]],
    device const float *Cbuf [[buffer(3)]],
    device float *Jpbuf [[buffer(4)]],
    device float *pstrain [[buffer(5)]],
    device atomic_uint *gm [[buffer(6)]],
    device atomic_uint *gv [[buffer(7)]],
    constant MpmParams &P [[buffer(8)]],
    uint gid [[thread_position_in_grid]])
{
  int p = int(gid);
  if (p >= P.np) return;
  int n = P.n;
  float xp0 = clamp((pos[p * 3 + 0] - P.dmin0) * P.inv_dx, 2.0f, float(n) - 3.01f);
  float xp1 = clamp((pos[p * 3 + 1] - P.dmin1) * P.inv_dx, 2.0f, float(n) - 3.01f);
  float xp2 = clamp((pos[p * 3 + 2] - P.dmin2) * P.inv_dx, 2.0f, float(n) - 3.01f);
  int bx0 = int(floor(xp0 - 0.5f)), bx1 = int(floor(xp1 - 0.5f)), bx2 = int(floor(xp2 - 0.5f));
  float fx0 = xp0 - float(bx0), fx1 = xp1 - float(bx1), fx2 = xp2 - float(bx2);
  float wx[3] = {0.5f * (1.5f - fx0) * (1.5f - fx0), 0.75f - (fx0 - 1.0f) * (fx0 - 1.0f), 0.5f * (fx0 - 0.5f) * (fx0 - 0.5f)};
  float wy[3] = {0.5f * (1.5f - fx1) * (1.5f - fx1), 0.75f - (fx1 - 1.0f) * (fx1 - 1.0f), 0.5f * (fx1 - 0.5f) * (fx1 - 0.5f)};
  float wz[3] = {0.5f * (1.5f - fx2) * (1.5f - fx2), 0.75f - (fx2 - 1.0f) * (fx2 - 1.0f), 0.5f * (fx2 - 0.5f) * (fx2 - 0.5f)};

  float Fo[9], Cp[9], Fp[9], tau[9];
  for (int k = 0; k < 9; ++k) { Fo[k] = Fbuf[p * 9 + k]; Cp[k] = Cbuf[p * 9 + k]; }
  for (int r = 0; r < 3; ++r)
    for (int c = 0; c < 3; ++c) {
      float acc = 0.0f;
      for (int k = 0; k < 3; ++k) {
        float inc = ((r == k) ? 1.0f : 0.0f) + P.dt * Cp[r * 3 + k];
        acc += inc * Fo[k * 3 + c];
      }
      Fp[r * 3 + c] = acc;
    }

  if (P.material_id == 3) {
    float trC = Cp[0] + Cp[4] + Cp[8];
    float Jv = clamp(Jpbuf[p] * (1.0f + P.dt * trC), 0.5f, 2.0f);
    Jpbuf[p] = Jv;
    float pres = max(0.0f, 0.25f * P.lam0 * (pow(Jv, -3.0f) - 1.0f));
    float visc = max(5.0f, P.mu0 * 0.08f);
    for (int r = 0; r < 3; ++r)
      for (int c = 0; c < 3; ++c)
        tau[r * 3 + c] = visc * (Cp[r * 3 + c] + Cp[c * 3 + r]) - ((r == c) ? pres : 0.0f);
    for (int k = 0; k < 9; ++k) Fp[k] = (k % 4 == 0) ? 1.0f : 0.0f;
  } else {
    float U[9], V[9], sig[3];
    mpm_svd3x3(Fp, U, sig, V);
    for (int k = 0; k < 3; ++k) sig[k] = clamp(sig[k], 0.15f, 3.0f);
    float hard = (P.material_id == 0) ? exp(clamp(P.hardening * (1.0f - Jpbuf[p]), -1.5f, 3.5f)) : 1.0f;
    float mu = P.mu0 * hard, lam = P.lam0 * hard;
    if (P.material_id == 0) {
      float ratio = 1.0f;
      for (int k = 0; k < 3; ++k) {
        float sc = clamp(sig[k], 1.0f - 0.025f, 1.0f + 0.0075f);
        ratio *= sig[k] / sc;
        pstrain[p] += abs(sig[k] - sc);
        sig[k] = sc;
      }
      Jpbuf[p] = clamp(Jpbuf[p] * ratio, 0.4f, 2.5f);
    } else if (P.material_id == 1) {
      float e0 = log(sig[0]), e1 = log(sig[1]), e2 = log(sig[2]);
      float tr = e0 + e1 + e2;
      if (tr > 0.0f) {
        pstrain[p] += tr;
        sig[0] = sig[1] = sig[2] = 1.0f;
      } else {
        float mn = tr / 3.0f;
        float d0 = e0 - mn, d1 = e1 - mn, d2 = e2 - mn;
        float dn = sqrt(d0 * d0 + d1 * d1 + d2 * d2);
        float dg = dn + ((3.0f * lam + 2.0f * mu) / max(1.0f, 2.0f * mu)) * P.dp_alpha * tr;
        if (dg > 0.0f && dn > 1e-6f) {
          float sc = max(0.0f, 1.0f - dg / dn);
          pstrain[p] += dg;
          sig[0] = exp(mn + d0 * sc); sig[1] = exp(mn + d1 * sc); sig[2] = exp(mn + d2 * sc);
        }
      }
    } else if (P.material_id == 2) {
      float e0 = log(sig[0]), e1 = log(sig[1]), e2 = log(sig[2]);
      float mn = (e0 + e1 + e2) / 3.0f;
      float d0 = e0 - mn, d1 = e1 - mn, d2 = e2 - mn;
      float dn = sqrt(d0 * d0 + d1 * d1 + d2 * d2);
      float max_dn = max(0.01f, P.yield_stress / max(1.0f, 2.0f * mu));
      if (dn > max_dn && dn > 1e-6f) {
        float sc = max_dn / dn;
        pstrain[p] += (dn - max_dn);
        sig[0] = exp(mn + d0 * sc); sig[1] = exp(mn + d1 * sc); sig[2] = exp(mn + d2 * sc);
      }
    }
    for (int r = 0; r < 3; ++r)
      for (int c = 0; c < 3; ++c)
        Fp[r * 3 + c] = U[r * 3 + 0] * sig[0] * V[c * 3 + 0] + U[r * 3 + 1] * sig[1] * V[c * 3 + 1] + U[r * 3 + 2] * sig[2] * V[c * 3 + 2];
    float B[9];
    for (int r = 0; r < 3; ++r)
      for (int c = 0; c < 3; ++c)
        B[r * 3 + c] = Fp[r * 3 + 0] * Fp[c * 3 + 0] + Fp[r * 3 + 1] * Fp[c * 3 + 1] + Fp[r * 3 + 2] * Fp[c * 3 + 2];
    float vt = lam * log(clamp(sig[0] * sig[1] * sig[2], 0.15f, 4.0f));
    for (int r = 0; r < 3; ++r)
      for (int c = 0; c < 3; ++c)
        tau[r * 3 + c] = mu * (B[r * 3 + c] - (r == c ? 1.0f : 0.0f)) + (r == c ? vt : 0.0f);
  }
  for (int k = 0; k < 9; ++k) Fbuf[p * 9 + k] = Fp[k];

  float sk = -P.dt * P.p_vol * 4.0f * P.inv_dx * P.inv_dx;
  float aff[9];
  for (int k = 0; k < 9; ++k) aff[k] = sk * tau[k] + P.p_mass * Cp[k];
  float vx = vel[p * 3 + 0], vy = vel[p * 3 + 1], vz = vel[p * 3 + 2];

  for (int oz = 0; oz < 3; ++oz) {
    int gz = bx2 + oz;
    if (gz < 0 || gz >= n) continue;
    float dz_m = (float(oz) - fx2) * P.dx;
    for (int oy = 0; oy < 3; ++oy) {
      int gy = bx1 + oy;
      if (gy < 0 || gy >= n) continue;
      float wyz = wy[oy] * wz[oz];
      float dy_m = (float(oy) - fx1) * P.dx;
      for (int ox = 0; ox < 3; ++ox) {
        int gx = bx0 + ox;
        if (gx < 0 || gx >= n) continue;
        float wt = wx[ox] * wyz;
        float dx_m = (float(ox) - fx0) * P.dx;
        int idx = (gz * n + gy) * n + gx;
        atomic_add_f32(&gm[idx], wt * P.p_mass);
        atomic_add_f32(&gv[idx * 3 + 0], wt * (P.p_mass * vx + aff[0] * dx_m + aff[1] * dy_m + aff[2] * dz_m));
        atomic_add_f32(&gv[idx * 3 + 1], wt * (P.p_mass * vy + aff[3] * dx_m + aff[4] * dy_m + aff[5] * dz_m));
        atomic_add_f32(&gv[idx * 3 + 2], wt * (P.p_mass * vz + aff[6] * dx_m + aff[7] * dy_m + aff[8] * dz_m));
      }
    }
  }
}

kernel void k_mpm_grid_op(
    device const float *gm [[buffer(0)]],
    device float *gv [[buffer(1)]],
    constant MpmParams &P [[buffer(2)]],
    uint3 gid [[thread_position_in_grid]])
{
  int n = P.n;
  int gx = int(gid.x), gy = int(gid.y), gz = int(gid.z);
  if (gx >= n || gy >= n || gz >= n) return;
  int idx = (gz * n + gy) * n + gx;
  float m = gm[idx];
  if (m <= 1e-12f) { gv[idx * 3 + 0] = gv[idx * 3 + 1] = gv[idx * 3 + 2] = 0.0f; return; }
  float vx = gv[idx * 3 + 0] / m + P.dt * P.g0;
  float vy = gv[idx * 3 + 1] / m + P.dt * P.g1;
  float vz = gv[idx * 3 + 2] / m + P.dt * P.g2;
  float bf = 1.0f - P.bound_fric;
  if (gx < 2 && vx < 0.0f) { vx = 0.0f; vy *= bf; vz *= bf; }
  if (gx > n - 3 && vx > 0.0f) { vx = 0.0f; vy *= bf; vz *= bf; }
  if (gy < 2 && vy < 0.0f) { vy = 0.0f; vx *= bf; vz *= bf; }
  if (gy > n - 3 && vy > 0.0f) { vy = 0.0f; vx *= bf; vz *= bf; }
  if (gz < 2 && vz < 0.0f) { vz = 0.0f; vx *= bf; vy *= bf; }
  if (gz > n - 3 && vz > 0.0f) { vz = 0.0f; vx *= bf; vy *= bf; }
  gv[idx * 3 + 0] = clamp(vx, -20.0f, 20.0f);
  gv[idx * 3 + 1] = clamp(vy, -20.0f, 20.0f);
  gv[idx * 3 + 2] = clamp(vz, -20.0f, 20.0f);
}

kernel void k_mpm_g2p(
    device float *pos [[buffer(0)]],
    device float *vel [[buffer(1)]],
    device float *Cbuf [[buffer(2)]],
    device const float *gv [[buffer(3)]],
    constant MpmParams &P [[buffer(4)]],
    uint gid [[thread_position_in_grid]])
{
  int p = int(gid);
  if (p >= P.np) return;
  int n = P.n;
  float xp0 = clamp((pos[p * 3 + 0] - P.dmin0) * P.inv_dx, 2.0f, float(n) - 3.01f);
  float xp1 = clamp((pos[p * 3 + 1] - P.dmin1) * P.inv_dx, 2.0f, float(n) - 3.01f);
  float xp2 = clamp((pos[p * 3 + 2] - P.dmin2) * P.inv_dx, 2.0f, float(n) - 3.01f);
  int bx0 = int(floor(xp0 - 0.5f)), bx1 = int(floor(xp1 - 0.5f)), bx2 = int(floor(xp2 - 0.5f));
  float fx0 = xp0 - float(bx0), fx1 = xp1 - float(bx1), fx2 = xp2 - float(bx2);
  float wx[3] = {0.5f * (1.5f - fx0) * (1.5f - fx0), 0.75f - (fx0 - 1.0f) * (fx0 - 1.0f), 0.5f * (fx0 - 0.5f) * (fx0 - 0.5f)};
  float wy[3] = {0.5f * (1.5f - fx1) * (1.5f - fx1), 0.75f - (fx1 - 1.0f) * (fx1 - 1.0f), 0.5f * (fx1 - 0.5f) * (fx1 - 0.5f)};
  float wz[3] = {0.5f * (1.5f - fx2) * (1.5f - fx2), 0.75f - (fx2 - 1.0f) * (fx2 - 1.0f), 0.5f * (fx2 - 0.5f) * (fx2 - 0.5f)};

  float nv0 = 0.0f, nv1 = 0.0f, nv2 = 0.0f;
  float nC[9] = {0, 0, 0, 0, 0, 0, 0, 0, 0};
  float ak = 4.0f * P.inv_dx * P.inv_dx;
  for (int oz = 0; oz < 3; ++oz) {
    int gz = bx2 + oz;
    if (gz < 0 || gz >= n) continue;
    float dz_m = (float(oz) - fx2) * P.dx;
    for (int oy = 0; oy < 3; ++oy) {
      int gy = bx1 + oy;
      if (gy < 0 || gy >= n) continue;
      float wyz = wy[oy] * wz[oz];
      float dy_m = (float(oy) - fx1) * P.dx;
      for (int ox = 0; ox < 3; ++ox) {
        int gx = bx0 + ox;
        if (gx < 0 || gx >= n) continue;
        float wt = wx[ox] * wyz;
        float dx_m = (float(ox) - fx0) * P.dx;
        int idx = (gz * n + gy) * n + gx;
        float gvx = gv[idx * 3 + 0], gvy = gv[idx * 3 + 1], gvz = gv[idx * 3 + 2];
        nv0 += wt * gvx; nv1 += wt * gvy; nv2 += wt * gvz;
        float k = wt * ak;
        nC[0] += k * gvx * dx_m; nC[1] += k * gvx * dy_m; nC[2] += k * gvx * dz_m;
        nC[3] += k * gvy * dx_m; nC[4] += k * gvy * dy_m; nC[5] += k * gvy * dz_m;
        nC[6] += k * gvz * dx_m; nC[7] += k * gvz * dy_m; nC[8] += k * gvz * dz_m;
      }
    }
  }
  vel[p * 3 + 0] = nv0; vel[p * 3 + 1] = nv1; vel[p * 3 + 2] = nv2;
  for (int k = 0; k < 9; ++k) Cbuf[p * 9 + k] = nC[k];
  pos[p * 3 + 0] = clamp(pos[p * 3 + 0] + P.dt * nv0, P.dmin0 + 2.0f * P.dx, P.dmin0 + P.domain_size - 2.01f * P.dx);
  pos[p * 3 + 1] = clamp(pos[p * 3 + 1] + P.dt * nv1, P.dmin1 + 2.0f * P.dx, P.dmin1 + P.domain_size - 2.01f * P.dx);
  pos[p * 3 + 2] = clamp(pos[p * 3 + 2] + P.dt * nv2, P.dmin2 + 2.0f * P.dx, P.dmin2 + P.domain_size - 2.01f * P.dx);
}

/* ==================== 6. PARALLEL XPBD STRAND SOLVER ==================== */

struct XpbdStrandParams {
  int num_strands, pts_per_strand, iters, num_spheres;
  float dt, inv_dt, damp, alpha_s, alpha_b, floor_z;
  float gx, gy, gz, wx, wy, wz;
};

kernel void k_xpbd_strand_substep(
    device float *pos [[buffer(0)]],
    device float *vel [[buffer(1)]],
    device const float *rest_lens [[buffer(2)]],
    device const float *spheres [[buffer(3)]],
    constant XpbdStrandParams &P [[buffer(4)]],
    uint gid [[thread_position_in_grid]])
{
  int s = int(gid);
  if (s >= P.num_strands) return;
  int np = P.pts_per_strand;
  int base = s * np * 3;
  int rbase = s * (np - 1);
  float px[128], py[128], pz[128], ox[128], oy[128], oz[128];
  for (int i = 0; i < np; ++i) {
    ox[i] = px[i] = pos[base + i * 3 + 0];
    oy[i] = py[i] = pos[base + i * 3 + 1];
    oz[i] = pz[i] = pos[base + i * 3 + 2];
    if (i > 0) {
      float vx = (vel[base + i * 3 + 0] + (P.gx + P.wx) * P.dt) * P.damp;
      float vy = (vel[base + i * 3 + 1] + (P.gy + P.wy) * P.dt) * P.damp;
      float vz = (vel[base + i * 3 + 2] + (P.gz + P.wz) * P.dt) * P.damp;
      px[i] += vx * P.dt; py[i] += vy * P.dt; pz[i] += vz * P.dt;
    }
  }
  for (int it = 0; it < P.iters; ++it) {
    for (int i = 0; i < np - 1; ++i) {
      float w0 = (i == 0) ? 0.0f : 1.0f;
      float dx = px[i + 1] - px[i], dy = py[i + 1] - py[i], dz = pz[i + 1] - pz[i];
      float len = sqrt(dx * dx + dy * dy + dz * dz);
      if (len > 1e-6f) {
        float err = (len - rest_lens[rbase + i]) / ((w0 + 1.0f + P.alpha_s) * len);
        px[i] += w0 * err * dx; py[i] += w0 * err * dy; pz[i] += w0 * err * dz;
        px[i + 1] -= err * dx; py[i + 1] -= err * dy; pz[i + 1] -= err * dz;
      }
    }
    for (int i = 0; i < np - 2; ++i) {
      float w0 = (i == 0) ? 0.0f : 1.0f;
      float rest2 = rest_lens[rbase + i] + rest_lens[rbase + i + 1];
      float dx = px[i + 2] - px[i], dy = py[i + 2] - py[i], dz = pz[i + 2] - pz[i];
      float len = sqrt(dx * dx + dy * dy + dz * dz);
      if (len > 1e-6f && len < rest2) {
        float err = (len - rest2) / ((w0 + 1.0f + P.alpha_b) * len);
        px[i] += w0 * err * dx; py[i] += w0 * err * dy; pz[i] += w0 * err * dz;
        px[i + 2] -= err * dx; py[i + 2] -= err * dy; pz[i + 2] -= err * dz;
      }
    }
    for (int i = 1; i < np; ++i) {
      if (pz[i] < P.floor_z) pz[i] = P.floor_z;
      for (int k = 0; k < P.num_spheres; ++k) {
        float cx = spheres[k * 4 + 0], cy = spheres[k * 4 + 1], cz = spheres[k * 4 + 2], cr = spheres[k * 4 + 3];
        float rx = px[i] - cx, ry = py[i] - cy, rz = pz[i] - cz;
        float d = sqrt(rx * rx + ry * ry + rz * rz);
        if (d < cr && d > 1e-6f) {
          float sc = cr / d;
          px[i] = cx + rx * sc; py[i] = cy + ry * sc; pz[i] = cz + rz * sc;
        }
      }
    }
  }
  for (int i = 0; i < np; ++i) {
    pos[base + i * 3 + 0] = px[i]; pos[base + i * 3 + 1] = py[i]; pos[base + i * 3 + 2] = pz[i];
    if (i > 0) {
      vel[base + i * 3 + 0] = clamp((px[i] - ox[i]) * P.inv_dt, -25.0f, 25.0f);
      vel[base + i * 3 + 1] = clamp((py[i] - oy[i]) * P.inv_dt, -25.0f, 25.0f);
      vel[base + i * 3 + 2] = clamp((pz[i] - oz[i]) * P.inv_dt, -25.0f, 25.0f);
    }
  }
}

/* ==================== 7. RVO2 RECIPROCAL VELOCITY OBSTACLE CROWD ==================== */

struct CrowdRvoParams {
  int na, no, frame_idx, write_traj;
  float dt, radius, max_speed, neighbor_dist, time_horizon;
};

kernel void k_crowd_rvo_step(
    device const float *pos_in [[buffer(0)]],
    device const float *vel_in [[buffer(1)]],
    device const float *goals [[buffer(2)]],
    device const float *obs [[buffer(3)]],
    device float *pos_out [[buffer(4)]],
    device float *vel_out [[buffer(5)]],
    device float *traj_out [[buffer(6)]],
    device atomic_int *viol_cnt [[buffer(7)]],
    constant CrowdRvoParams &P [[buffer(8)]],
    uint gid [[thread_position_in_grid]])
{
  int i = int(gid);
  if (i >= P.na) return;
  float px = pos_in[i * 2 + 0], py = pos_in[i * 2 + 1];
  float vx = vel_in[i * 2 + 0], vy = vel_in[i * 2 + 1];
  float gx = goals[i * 2 + 0] - px, gy = goals[i * 2 + 1] - py;
  float gd = sqrt(gx * gx + gy * gy);
  float pvx = (gd > 1e-4f) ? (gx / gd) * min(P.max_speed, gd / max(0.05f, P.dt)) : 0.0f;
  float pvy = (gd > 1e-4f) ? (gy / gd) * min(P.max_speed, gd / max(0.05f, P.dt)) : 0.0f;
  float avx = pvx, avy = pvy;
  float nd2 = P.neighbor_dist * P.neighbor_dist;
  float r2_min = (2.0f * P.radius) * (2.0f * P.radius);
  float inv_tau = 1.0f / max(0.05f, P.time_horizon);
  float comb_r = 2.0f * P.radius * 1.12f;

  for (int j = 0; j < P.na; ++j) {
    if (j == i) continue;
    float rx = pos_in[j * 2 + 0] - px, ry = pos_in[j * 2 + 1] - py;
    float d2 = rx * rx + ry * ry;
    if (d2 > nd2) continue;
    if (d2 < 1e-9f) {
      if (i < j) atomic_fetch_add_explicit(viol_cnt, 1, memory_order_relaxed);
      float ang = float((i * 131 + j * 17) & 255) * (2.0f * kPi / 256.0f);
      avx -= cos(ang) * comb_r * inv_tau;
      avy -= sin(ang) * comb_r * inv_tau;
      continue;
    }
    float dist = sqrt(d2);
    if (d2 < r2_min * 0.85f && i < j) atomic_fetch_add_explicit(viol_cnt, 1, memory_order_relaxed);
    float rvx = vx - vel_in[j * 2 + 0], rvy = vy - vel_in[j * 2 + 1];
    float nx = rx / dist, ny = ry / dist;
    float approach = rvx * nx + rvy * ny;
    if (dist < comb_r) {
      float push = (comb_r - dist) * inv_tau * 1.4f;
      avx -= nx * push; avy -= ny * push;
    } else if (approach > 0.0f) {
      float ttc = (dist - comb_r) / max(1e-4f, approach);
      if (ttc < P.time_horizon) {
        float w = 0.5f * (P.time_horizon - ttc) * inv_tau * P.max_speed;
        avx += (-nx * 0.7f - ny * 0.7f) * w;
        avy += (-ny * 0.7f + nx * 0.7f) * w;
      }
    }
  }
  for (int k = 0; k < P.no; ++k) {
    float ox = obs[k * 3 + 0] - px, oy = obs[k * 3 + 1] - py, orad = obs[k * 3 + 2] + P.radius * 1.15f;
    float dist = sqrt(ox * ox + oy * oy);
    if (dist < orad + P.radius * 2.0f && dist > 1e-5f) {
      float nx = ox / dist, ny = oy / dist;
      float push = max(0.0f, orad + P.radius - dist) * inv_tau * 2.0f;
      avx += (-nx * 0.85f - ny * 0.52f) * push;
      avy += (-ny * 0.85f + nx * 0.52f) * push;
    }
  }
  float nvx = vx * 0.35f + avx * 0.65f;
  float nvy = vy * 0.35f + avy * 0.65f;
  float sp = sqrt(nvx * nvx + nvy * nvy);
  if (sp > P.max_speed && sp > 1e-6f) { nvx *= P.max_speed / sp; nvy *= P.max_speed / sp; }
  float npx = px + nvx * P.dt, npy = py + nvy * P.dt;
  vel_out[i * 2 + 0] = nvx; vel_out[i * 2 + 1] = nvy;
  pos_out[i * 2 + 0] = npx; pos_out[i * 2 + 1] = npy;
  if (P.write_traj != 0) {
    int tidx = (P.frame_idx * P.na + i) * 2;
    traj_out[tidx + 0] = npx; traj_out[tidx + 1] = npy;
  }
}
)MSL";
