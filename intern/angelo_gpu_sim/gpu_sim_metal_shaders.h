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
  float d = dens[i], t = temp[i];
  float fl = P.is_fire ? fuel[i] : 0.0f;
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
  dens[i] = d; temp[i] = t;
  if (P.is_fire) {
    fuel[i] = fl;
  }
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
    device float *prev_pos [[buffer(4)]],
    constant XpbdStrandParams &P [[buffer(5)]],
    uint gid [[thread_position_in_grid]])
{
  int s = int(gid);
  if (s >= P.num_strands) return;
  int np = P.pts_per_strand;
  int base = s * np * 3;
  int rbase = s * (np - 1);
  for (int i = 0; i < np; ++i) {
    int bi = base + i * 3;
    float px = pos[bi + 0], py = pos[bi + 1], pz = pos[bi + 2];
    prev_pos[bi + 0] = px; prev_pos[bi + 1] = py; prev_pos[bi + 2] = pz;
    if (i > 0) {
      float vx = (vel[bi + 0] + (P.gx + P.wx) * P.dt) * P.damp;
      float vy = (vel[bi + 1] + (P.gy + P.wy) * P.dt) * P.damp;
      float vz = (vel[bi + 2] + (P.gz + P.wz) * P.dt) * P.damp;
      pos[bi + 0] = px + vx * P.dt;
      pos[bi + 1] = py + vy * P.dt;
      pos[bi + 2] = pz + vz * P.dt;
    }
  }
  for (int it = 0; it < P.iters; ++it) {
    for (int i = 0; i < np - 1; ++i) {
      float w0 = (i == 0) ? 0.0f : 1.0f;
      int b0 = base + i * 3, b1 = base + (i + 1) * 3;
      float dx = pos[b1 + 0] - pos[b0 + 0], dy = pos[b1 + 1] - pos[b0 + 1], dz = pos[b1 + 2] - pos[b0 + 2];
      float len = sqrt(dx * dx + dy * dy + dz * dz);
      if (len > 1e-6f) {
        float err = (len - rest_lens[rbase + i]) / ((w0 + 1.0f + P.alpha_s) * len);
        pos[b0 + 0] += w0 * err * dx; pos[b0 + 1] += w0 * err * dy; pos[b0 + 2] += w0 * err * dz;
        pos[b1 + 0] -= err * dx; pos[b1 + 1] -= err * dy; pos[b1 + 2] -= err * dz;
      }
    }
    for (int i = 0; i < np - 2; ++i) {
      float w0 = (i == 0) ? 0.0f : 1.0f;
      int b0 = base + i * 3, b2 = base + (i + 2) * 3;
      float rest2 = rest_lens[rbase + i] + rest_lens[rbase + i + 1];
      float dx = pos[b2 + 0] - pos[b0 + 0], dy = pos[b2 + 1] - pos[b0 + 1], dz = pos[b2 + 2] - pos[b0 + 2];
      float len = sqrt(dx * dx + dy * dy + dz * dz);
      if (len > 1e-6f && len < rest2) {
        float err = (len - rest2) / ((w0 + 1.0f + P.alpha_b) * len);
        pos[b0 + 0] += w0 * err * dx; pos[b0 + 1] += w0 * err * dy; pos[b0 + 2] += w0 * err * dz;
        pos[b2 + 0] -= err * dx; pos[b2 + 1] -= err * dy; pos[b2 + 2] -= err * dz;
      }
    }
    for (int i = 1; i < np; ++i) {
      int bi = base + i * 3;
      float px = pos[bi + 0], py = pos[bi + 1], pz = pos[bi + 2];
      if (pz < P.floor_z) pz = P.floor_z;
      for (int k = 0; k < P.num_spheres; ++k) {
        float cx = spheres[k * 4 + 0], cy = spheres[k * 4 + 1], cz = spheres[k * 4 + 2], cr = spheres[k * 4 + 3];
        float rx = px - cx, ry = py - cy, rz = pz - cz;
        float d = sqrt(rx * rx + ry * ry + rz * rz);
        if (d < cr && d > 1e-6f) {
          float sc = cr / d;
          px = cx + rx * sc; py = cy + ry * sc; pz = cz + rz * sc;
        }
      }
      pos[bi + 0] = px; pos[bi + 1] = py; pos[bi + 2] = pz;
    }
  }
  for (int i = 1; i < np; ++i) {
    int bi = base + i * 3;
    vel[bi + 0] = clamp((pos[bi + 0] - prev_pos[bi + 0]) * P.inv_dt, -25.0f, 25.0f);
    vel[bi + 1] = clamp((pos[bi + 1] - prev_pos[bi + 1]) * P.inv_dt, -25.0f, 25.0f);
    vel[bi + 2] = clamp((pos[bi + 2] - prev_pos[bi + 2]) * P.inv_dt, -25.0f, 25.0f);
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

/* ==================== 8. GEODESIC VOXEL PARALLEL WAVE RELAXATION ==================== */

struct GeodesicParams {
  int n;
  float voxel_size;
};

kernel void k_geodesic_relax(
    device const uchar *solid [[buffer(0)]],
    device const float *dist_in [[buffer(1)]],
    device float *dist_out [[buffer(2)]],
    device atomic_uint *changed [[buffer(3)]],
    constant GeodesicParams &P [[buffer(4)]],
    uint3 gid [[thread_position_in_grid]])
{
  int n = P.n;
  int x = int(gid.x), y = int(gid.y), z = int(gid.z);
  if (x >= n || y >= n || z >= n) return;
  uint idx = idx3(x, y, z, n);
  float best = dist_in[idx];
  if (solid[idx] == 0) {
    dist_out[idx] = best;
    return;
  }
  float vs = P.voxel_size;
  float orig = best;
  for (int dz = -1; dz <= 1; ++dz) {
    int nz = z + dz;
    if (nz < 0 || nz >= n) continue;
    for (int dy = -1; dy <= 1; ++dy) {
      int ny = y + dy;
      if (ny < 0 || ny >= n) continue;
      for (int dx = -1; dx <= 1; ++dx) {
        if (dx == 0 && dy == 0 && dz == 0) continue;
        int nx = x + dx;
        if (nx < 0 || nx >= n) continue;
        uint nidx = idx3(nx, ny, nz, n);
        if (solid[nidx] == 0) continue;
        int manh = abs(dx) + abs(dy) + abs(dz);
        if (manh > 1) {
          bool bridge = (dx != 0 && solid[idx3(nx, y, z, n)] != 0) ||
                        (dy != 0 && solid[idx3(x, ny, z, n)] != 0) ||
                        (dz != 0 && solid[idx3(x, y, nz, n)] != 0);
          if (!bridge) continue;
        }
        float step = (manh == 1) ? vs : ((manh == 2) ? (vs * 1.41421356f) : (vs * 1.73205081f));
        float cand = dist_in[nidx] + step;
        if (cand < best) best = cand;
      }
    }
  }
  dist_out[idx] = best;
  if (best + 1e-6f < orig) {
    if (atomic_load_explicit(changed, memory_order_relaxed) == 0u) {
      atomic_store_explicit(changed, 1u, memory_order_relaxed);
    }
  }
}

/* ==================== 9. QUAD RETOPOLOGY 4-ROSY & EXTRINSIC POSITION SMOOTH ==================== */

struct RetopoSmoothParams {
  int num_verts;
  int color_start;
  int color_count;
  float scale;
  float inv_scale;
  float damping;
};

inline float3 proj_tan(float3 v, float3 n) {
  return v - n * dot(v, n);
}

inline float3 match_4rosy(float3 ref_v, float3 n, float3 cand_v) {
  float3 c0 = proj_tan(cand_v, n);
  float l0 = length(c0);
  c0 = (l0 > 1e-7f) ? (c0 / l0) : ref_v;
  float3 c1 = cross(n, c0);
  float d0 = dot(ref_v, c0);
  float d1 = dot(ref_v, c1);
  if (fabs(d0) >= fabs(d1)) return (d0 >= 0.0f) ? c0 : -c0;
  return (d1 >= 0.0f) ? c1 : -c1;
}

kernel void k_retopo_smooth_orient(
    device const int *csr_row [[buffer(0)]],
    device const int *csr_nbr [[buffer(1)]],
    device const int *color_verts [[buffer(2)]],
    device const float *normals [[buffer(3)]],
    device const uchar *fixed_mask [[buffer(4)]],
    device float *orient [[buffer(5)]],
    constant RetopoSmoothParams &P [[buffer(6)]],
    uint gid [[thread_position_in_grid]])
{
  if (int(gid) >= P.color_count) return;
  int v = color_verts[P.color_start + int(gid)];
  if (v < 0 || v >= P.num_verts) return;
  if (fixed_mask[v] != 0) return;
  int r0 = csr_row[v], r1 = csr_row[v + 1];
  if (r1 <= r0) return;
  float3 nv = float3(normals[v * 3], normals[v * 3 + 1], normals[v * 3 + 2]);
  float3 cur = float3(orient[v * 3], orient[v * 3 + 1], orient[v * 3 + 2]);
  float3 acc = cur * (1.0f - P.damping);
  float wn = P.damping / float(r1 - r0);
  for (int e = r0; e < r1; ++e) {
    int nb = csr_nbr[e];
    float3 ov = float3(orient[nb * 3], orient[nb * 3 + 1], orient[nb * 3 + 2]);
    acc += match_4rosy(cur, nv, ov) * wn;
  }
  acc = proj_tan(acc, nv);
  float len = length(acc);
  if (len > 1e-7f) {
    acc /= len;
    orient[v * 3 + 0] = acc.x;
    orient[v * 3 + 1] = acc.y;
    orient[v * 3 + 2] = acc.z;
  }
}

kernel void k_retopo_smooth_pos(
    device const int *csr_row [[buffer(0)]],
    device const int *csr_nbr [[buffer(1)]],
    device const int *color_verts [[buffer(2)]],
    device const float *normals [[buffer(3)]],
    device const uchar *fixed_mask [[buffer(4)]],
    device const float *orient [[buffer(5)]],
    device float *pos [[buffer(6)]],
    constant RetopoSmoothParams &P [[buffer(7)]],
    uint gid [[thread_position_in_grid]])
{
  if (int(gid) >= P.color_count) return;
  int v = color_verts[P.color_start + int(gid)];
  if (v < 0 || v >= P.num_verts) return;
  if (fixed_mask[v] != 0) return;
  int r0 = csr_row[v], r1 = csr_row[v + 1];
  if (r1 <= r0) return;
  float3 nv = float3(normals[v * 3], normals[v * 3 + 1], normals[v * 3 + 2]);
  float3 ov = float3(orient[v * 3], orient[v * 3 + 1], orient[v * 3 + 2]);
  float3 tv = cross(nv, ov);
  float3 pv = float3(pos[v * 3], pos[v * 3 + 1], pos[v * 3 + 2]);
  float3 acc = float3(0.0f);
  for (int e = r0; e < r1; ++e) {
    int nb = csr_nbr[e];
    float3 pn = float3(pos[nb * 3], pos[nb * 3 + 1], pos[nb * 3 + 2]);
    float3 diff = pv - pn;
    float ku = rint(dot(diff, ov) * P.inv_scale);
    float kv = rint(dot(diff, tv) * P.inv_scale);
    acc += pn + (ku * ov + kv * tv) * P.scale;
  }
  float3 avg = acc / float(r1 - r0);
  float3 delta = proj_tan((avg - pv) * P.damping, nv);
  pos[v * 3 + 0] = pv.x + delta.x;
  pos[v * 3 + 1] = pv.y + delta.y;
  pos[v * 3 + 2] = pv.z + delta.z;
}

/* ==================== 10. UV PACKING PARALLEL BIT-PACKED OCCUPANCY SCAN ==================== */

struct UvScanParams {
  int res;
  int canvas_words;
  int bm_w;
  int bm_h;
  int bm_words;
  int step;
  int max_used_x;
  int max_used_y;
};

kernel void k_uv_pack_scan(
    device const uint *canvas [[buffer(0)]],
    device const uint *bm [[buffer(1)]],
    device atomic_uint *best_packed [[buffer(2)]],
    constant UvScanParams &P [[buffer(3)]],
    uint2 gid [[thread_position_in_grid]])
{
  int ox = int(gid.x) * P.step;
  int oy = int(gid.y) * P.step;
  if (ox + P.bm_w > P.res || oy + P.bm_h > P.res) return;
  int ws = ox >> 5;
  int bs = ox & 31;
  for (int y = 0; y < P.bm_h; ++y) {
    int crow = (oy + y) * P.canvas_words;
    int brow = y * P.bm_words;
    for (int w = 0; w < P.bm_words; ++w) {
      uint m = bm[brow + w];
      if (m == 0u) continue;
      int dw = ws + w;
      if (bs == 0) {
        if ((canvas[crow + dw] & m) != 0u) return;
      } else {
        if ((canvas[crow + dw] & (m << uint(bs))) != 0u) return;
        if (dw + 1 < P.canvas_words && (canvas[crow + dw + 1] & (m >> uint(32 - bs))) != 0u) return;
      }
    }
  }
  /* Pack score into top 12 bits, oy into middle 10 bits, ox into bottom 10 bits for atomic_min. */
  uint ext = uint(max(P.max_used_y, oy + P.bm_h) + max(P.max_used_x, ox + P.bm_w));
  uint key = ((ext & 0xFFFu) << 20u) | ((uint(oy) & 0x3FFu) << 10u) | (uint(ox) & 0x3FFu);
  atomic_fetch_min_explicit(best_packed, key, memory_order_relaxed);
}

/* ==================== 11. COMPOSABLE PROCEDURAL TEXTURE DAG KERNEL ==================== */

struct ProcDagParams {
  int op_kind;
  int res;
  uint seed;
  int octaves;
  int blend_mode;
  uint input_flags;
  float scale;
  float p0, p1, p2, p3, p4;
};

inline uint pcg_h(uint x) {
  uint s = x * 747796405u + 2891336453u;
  uint w = ((s >> ((s >> 28u) + 4u)) ^ s) * 277803737u;
  return (w >> 22u) ^ w;
}

inline float h2f(int ix, int iy, uint seed) {
  uint h = pcg_h(uint(ix) * 374761393u + uint(iy) * 668265263u + seed * 1442695041u);
  return float(h & 0x00FFFFFFu) * (1.0f / 16777216.0f);
}

inline float t_vnoise(float u, float v, int per, uint seed) {
  float x = u * float(per), y = v * float(per);
  int x0 = int(floor(x)), y0 = int(floor(y));
  float fx = x - float(x0), fy = y - float(y0);
  float sx = fx * fx * (3.0f - 2.0f * fx), sy = fy * fy * (3.0f - 2.0f * fy);
  int wx0 = ((x0 % per) + per) % per, wx1 = (wx0 + 1) % per;
  int wy0 = ((y0 % per) + per) % per, wy1 = (wy0 + 1) % per;
  float nx0 = mix(h2f(wx0, wy0, seed), h2f(wx1, wy0, seed), sx);
  float nx1 = mix(h2f(wx0, wy1, seed), h2f(wx1, wy1, seed), sx);
  return mix(nx0, nx1, sy);
}

inline float sample_wrap_m(device const float *img, int res, float u, float v) {
  float x = fract(u) * float(res), y = fract(v) * float(res);
  int x0 = int(floor(x)) % res, y0 = int(floor(y)) % res;
  int x1 = (x0 + 1) % res, y1 = (y0 + 1) % res;
  float tx = fract(x), ty = fract(y);
  float c0 = mix(img[y0 * res + x0], img[y0 * res + x1], tx);
  float c1 = mix(img[y1 * res + x0], img[y1 * res + x1], tx);
  return mix(c0, c1, ty);
}

kernel void k_proc_dag_op(
    device const float *in_a [[buffer(0)]],
    device const float *in_b [[buffer(1)]],
    device float *out_buf [[buffer(2)]],
    constant ProcDagParams &P [[buffer(3)]],
    uint2 gid [[thread_position_in_grid]])
{
  int x = int(gid.x), y = int(gid.y), res = P.res;
  if (x >= res || y >= res) return;
  int idx = y * res + x;
  float inv_res = 1.0f / float(res);
  float u = float(x) * inv_res, v = float(y) * inv_res;
  if (P.op_kind == 0) {
    int oct = clamp(P.octaves, 1, 8);
    float pers = clamp(P.p0 > 0.0f ? P.p0 : 0.5f, 0.1f, 0.95f);
    float lac = clamp(P.p1 > 0.0f ? P.p1 : 2.0f, 1.2f, 4.0f);
    int per = max(2, int(rint(max(1.0f, P.scale))));
    float amp = 1.0f, norm = 0.0f, acc = 0.0f;
    for (int o = 0; o < oct; ++o) {
      acc += amp * t_vnoise(u, v, per, P.seed + uint(o) * 97u);
      norm += amp; amp *= pers;
      per = max(per + 1, int(rint(float(per) * lac)));
    }
    out_buf[idx] = clamp(acc / max(1e-6f, norm), 0.0f, 1.0f);
  } else if (P.op_kind == 1) {
    int cells = max(2, int(rint(max(1.0f, P.scale))));
    float jitter = clamp(P.p3 > 0.0f ? P.p3 : 0.85f, 0.0f, 1.0f);
    float gx = u * float(cells), gy = v * float(cells);
    int cx = int(floor(gx)), cy = int(floor(gy));
    float d1 = 1e9f, d2 = 1e9f;
    for (int oy = -1; oy <= 1; ++oy) {
      for (int ox = -1; ox <= 1; ++ox) {
        int nx = ((cx + ox) % cells + cells) % cells;
        int ny = ((cy + oy) % cells + cells) % cells;
        float px = float(cx + ox) + 0.5f + (h2f(nx, ny, P.seed) - 0.5f) * jitter;
        float py = float(cy + oy) + 0.5f + (h2f(nx, ny, P.seed + 19937u) - 0.5f) * jitter;
        float dist = length(float2(gx - px, gy - py));
        if (dist < d1) { d2 = d1; d1 = dist; } else if (dist < d2) { d2 = dist; }
      }
    }
    out_buf[idx] = clamp((P.p0 >= 0.5f) ? (d2 - d1) : d1, 0.0f, 1.0f);
  } else if (P.op_kind == 2) {
    int xp = (x + 1) % res, xm = (x + res - 1) % res;
    int yp = (y + 1) % res, ym = (y + res - 1) % res;
    float gx = (in_b[y * res + xp] - in_b[y * res + xm]) * 0.5f;
    float gy = (in_b[yp * res + x] - in_b[ym * res + x]) * 0.5f;
    out_buf[idx] = clamp(sample_wrap_m(in_a, res, u + gx * P.p0 * 0.1f, v + gy * P.p0 * 0.1f), 0.0f, 1.0f);
  } else if (P.op_kind == 3) {
    float intensity = P.p0 * 0.02f;
    int samples = clamp(int(rint(P.p2)), 2, 16);
    float cu = u, cv = v, acc = in_a[idx];
    for (int s = 1; s < samples; ++s) {
      int ix = int(floor(fract(cu) * float(res))) % res;
      int iy = int(floor(fract(cv) * float(res))) % res;
      float gx = (in_b[iy * res + ((ix + 1) % res)] - in_b[iy * res + ((ix + res - 1) % res)]) * 0.5f;
      float gy = (in_b[((iy + 1) % res) * res + ix] - in_b[((iy + res - 1) % res) * res + ix]) * 0.5f;
      cu += gx * intensity; cv += gy * intensity;
      acc += sample_wrap_m(in_a, res, cu, cv);
    }
    out_buf[idx] = clamp(acc / float(samples), 0.0f, 1.0f);
  } else if (P.op_kind == 4) {
    float t = clamp((in_a[idx] - P.p0) / max(1e-5f, P.p1 - P.p0), 0.0f, 1.0f);
    t = pow(t, 1.0f / clamp(P.p2 > 0.0f ? P.p2 : 1.0f, 0.05f, 10.0f));
    out_buf[idx] = clamp(mix(P.p3, P.p4, t), 0.0f, 1.0f);
  } else if (P.op_kind == 5) {
    float hw = max(1e-4f, (1.0f - clamp(P.p1, 0.0f, 0.999f)) * 0.5f);
    out_buf[idx] = clamp((in_a[idx] - (P.p0 - hw)) / max(1e-5f, 2.0f * hw), 0.0f, 1.0f);
  } else if (P.op_kind == 6) {
    float a = (P.input_flags & 1u) ? in_a[idx] : 0.0f;
    float b = (P.input_flags & 2u) ? in_b[idx] : 0.0f;
    float f = clamp(P.p2, 0.0f, 1.0f);
    float rv = b;
    if (P.blend_mode == 1) rv = a + b;
    else if (P.blend_mode == 2) rv = a * b;
    else if (P.blend_mode == 3) rv = 1.0f - (1.0f - a) * (1.0f - b);
    else if (P.blend_mode == 4) rv = max(a, b);
    else if (P.blend_mode == 5) rv = min(a, b);
    else if (P.blend_mode == 6) rv = (a < 0.5f) ? (2.0f * a * b) : (1.0f - 2.0f * (1.0f - a) * (1.0f - b));
    out_buf[idx] = clamp(mix(a, rv, f), 0.0f, 1.0f);
  } else if (P.op_kind == 7) {
    float str = (P.p0 > 0.0f) ? P.p0 : 2.4f;
    int xp = (x + 1) % res, xm = (x + res - 1) % res;
    int yp = (y + 1) % res, ym = (y + res - 1) % res;
    float dhx = (in_a[y * res + xp] - in_a[y * res + xm]) * str;
    float dhy = (in_a[yp * res + x] - in_a[ym * res + x]) * str;
    float il = rsqrt(dhx * dhx + dhy * dhy + 1.0f);
    out_buf[idx * 3 + 0] = 0.5f * (-dhx * il) + 0.5f;
    out_buf[idx * 3 + 1] = 0.5f * (-dhy * il) + 0.5f;
    out_buf[idx * 3 + 2] = 0.5f * il + 0.5f;
  } else if (P.op_kind == 8) {
    float str = (P.p0 > 0.0f) ? P.p0 : 1.0f;
    int rad = clamp(int(rint(P.p1 > 0.0f ? P.p1 : 8.0f)), 1, 32);
    float h0 = in_a[idx], occ = 0.0f;
    for (int dir = 0; dir < 8; ++dir) {
      float ang = float(dir) * (2.0f * kPi / 8.0f);
      float dx = cos(ang), dy = sin(ang), ms = 0.0f;
      for (int step = 1; step <= rad; ++step) {
        int sx = ((x + int(rint(dx * float(step)))) % res + res) % res;
        int sy = ((y + int(rint(dy * float(step)))) % res + res) % res;
        float sl = (in_a[sy * res + sx] - h0) / (float(step) * inv_res * 8.0f + 1e-4f);
        if (sl > ms) ms = sl;
      }
      occ += ms * rsqrt(1.0f + ms * ms);
    }
    out_buf[idx] = clamp(1.0f - (occ * 0.125f) * str, 0.0f, 1.0f);
  }
}

/* ==================== v4.0.0: WHITEWATER & 128x128 DIRTY-TILE PBR ==================== */

struct WhitewaterParams {
  int32_t np;
  float h;
  float inv_h;
  float h2;
  float ta_lo;
  float ta_hi;
  float wc_lo;
  float wc_hi;
  float ke_lo;
  float ke_hi;
};

static inline float ww_ramp(float val, float lo, float hi) {
  return clamp((val - lo) / max(1e-5f, hi - lo), 0.0f, 1.0f);
}

kernel void k_whitewater_eval(
    device const float *liq_pos [[buffer(0)]],
    device const float *liq_vel [[buffer(1)]],
    device const int32_t *cell_head [[buffer(2)]],
    device const int32_t *cell_next [[buffer(3)]],
    device float *out_score [[buffer(4)]],
    device int32_t *out_kind [[buffer(5)]],
    device float *out_nrm [[buffer(6)]],
    constant WhitewaterParams &P [[buffer(7)]],
    uint gid [[thread_position_in_grid]])
{
  int32_t i = int32_t(gid);
  if (i >= P.np) return;
  float px = liq_pos[i * 3 + 0], py = liq_pos[i * 3 + 1], pz = liq_pos[i * 3 + 2];
  float vx = liq_vel[i * 3 + 0], vy = liq_vel[i * 3 + 1], vz = liq_vel[i * 3 + 2];
  float speed2 = vx * vx + vy * vy + vz * vz;
  float ke_pot = ww_ramp(speed2, P.ke_lo, P.ke_hi);
  int32_t cx0 = int32_t(floor(px * P.inv_h));
  int32_t cy0 = int32_t(floor(py * P.inv_h));
  int32_t cz0 = int32_t(floor(pz * P.inv_h));
  float vdiff_sum = 0.0f, nx = 0.0f, ny = 0.0f, nz = 0.0f;
  int32_t nbr_count = 0;
  for (int32_t dz = -1; dz <= 1; ++dz) {
    for (int32_t dy = -1; dy <= 1; ++dy) {
      for (int32_t dx = -1; dx <= 1; ++dx) {
        uint hsh = (uint(cx0 + dx) * 73856093u ^ uint(cy0 + dy) * 19349663u ^ uint(cz0 + dz) * 83492791u) & 16383u;
        int32_t j = cell_head[hsh];
        int32_t guard = 0;
        while (j >= 0 && guard < 48) {
          if (j != i) {
            float rx = px - liq_pos[j * 3 + 0];
            float ry = py - liq_pos[j * 3 + 1];
            float rz = pz - liq_pos[j * 3 + 2];
            float r2 = rx * rx + ry * ry + rz * rz;
            if (r2 > 1e-10f && r2 < P.h2) {
              float r = sqrt(r2);
              float inv_r = 1.0f / r;
              float w = 1.0f - r * P.inv_h;
              float dvx = vx - liq_vel[j * 3 + 0];
              float dvy = vy - liq_vel[j * 3 + 1];
              float dvz = vz - liq_vel[j * 3 + 2];
              float dvm = sqrt(dvx * dvx + dvy * dvy + dvz * dvz);
              float align = (dvm > 1e-5f) ? (1.0f - (dvx * rx + dvy * ry + dvz * rz) * inv_r / dvm) : 0.0f;
              vdiff_sum += dvm * max(0.0f, align) * w;
              nx += rx * inv_r * w;
              ny += ry * inv_r * w;
              nz += rz * inv_r * w;
              nbr_count++;
            }
          }
          j = cell_next[j];
          ++guard;
        }
      }
    }
  }
  float nlen = sqrt(nx * nx + ny * ny + nz * nz);
  if (nlen > 1e-5f) { nx /= nlen; ny /= nlen; nz /= nlen; } else { nz = 1.0f; }
  out_nrm[i * 3 + 0] = nx; out_nrm[i * 3 + 1] = ny; out_nrm[i * 3 + 2] = nz;
  float curv_sum = 0.0f;
  float v_dot_n = vx * nx + vy * ny + vz * nz;
  if (nbr_count < 14 && v_dot_n > 0.0f) {
    curv_sum = (1.0f - float(nbr_count) / 14.0f) * max(0.0f, nz) * (0.4f + v_dot_n);
  }
  float ta_pot = ww_ramp(vdiff_sum, P.ta_lo, P.ta_hi);
  float wc_pot = ww_ramp(curv_sum, P.wc_lo, P.wc_hi);
  out_score[i] = ke_pot * (0.65f * ta_pot + 0.85f * wc_pot) + 0.25f * wc_pot;
  out_kind[i] = (nbr_count <= 5 && (vz > 0.25f || speed2 > P.ke_hi)) ? 1 : (nbr_count >= 16 ? 2 : 0);
}

struct PbrLayerGPU {
  int32_t blend_mode;
  int32_t mask_kind;
  int32_t mask_invert;
  int32_t has_paint_rgba;
  int32_t has_paint_rmh;
  int32_t paint_slot;
  float opacity;
  float mask_threshold;
  float mask_contrast;
  float base_r, base_g, base_b;
  float roughness;
  float metallic;
  float height_val;
  float height_blend_contrast;
};

struct PbrTilesParams {
  int32_t res;
  int32_t tile_size;
  int32_t num_dirty_tiles;
  int32_t num_layers;
  int32_t num_paint_slots;
  uint32_t map_flags; /* 1=curv, 2=ao, 4=thick, 8=world_up, 16=rgba, 32=rmh */
  float base_r, base_g, base_b;
  float base_rough;
  float base_metal;
  float base_height;
  float normal_strength;
};

static inline float pbr_blend_c(float dst, float src, int32_t mode) {
  if (mode == 1) return dst * src;
  if (mode == 2) return clamp(dst + src, 0.0f, 1.0f);
  if (mode == 3) return 1.0f - (1.0f - dst) * (1.0f - src);
  if (mode == 4) return (dst < 0.5f) ? (2.0f * dst * src) : (1.0f - 2.0f * (1.0f - dst) * (1.0f - src));
  return src;
}

kernel void k_pbr_dirty_tiles(
    device const int32_t *dirty_tiles [[buffer(0)]],
    device const PbrLayerGPU *layers [[buffer(1)]],
    device const float *curv_map [[buffer(2)]],
    device const float *ao_map [[buffer(3)]],
    device const float *thick_map [[buffer(4)]],
    device const float *world_up_map [[buffer(5)]],
    device const float *paint_rgba [[buffer(6)]],
    device const float *paint_rmh [[buffer(7)]],
    device float *out_color [[buffer(8)]],
    device float *out_rough [[buffer(9)]],
    device float *out_metal [[buffer(10)]],
    device float *out_height [[buffer(11)]],
    constant PbrTilesParams &P [[buffer(12)]],
    uint3 gid [[thread_position_in_grid]])
{
  int32_t ti = int32_t(gid.z);
  if (ti >= P.num_dirty_tiles) return;
  int32_t lx = int32_t(gid.x), ly = int32_t(gid.y);
  if (lx >= P.tile_size || ly >= P.tile_size) return;
  int32_t x = dirty_tiles[ti * 2 + 0] * P.tile_size + lx;
  int32_t y = dirty_tiles[ti * 2 + 1] * P.tile_size + ly;
  if (x < 0 || y < 0 || x >= P.res || y >= P.res) return;

  uint idx = uint(y) * uint(P.res) + uint(x);
  uint n_px = uint(P.res) * uint(P.res);
  float v_norm = float(y) / float(max(1, P.res - 1));
  float cr = P.base_r, cg = P.base_g, cb = P.base_b;
  float rgh = P.base_rough, mtl = P.base_metal, hgt = P.base_height;

  for (int32_t li = 0; li < P.num_layers; ++li) {
    PbrLayerGPU L = layers[li];
    float mask = 1.0f;
    float thr = clamp(L.mask_threshold, 0.0f, 1.0f);
    float ctr = max(0.05f, L.mask_contrast);
    if (L.mask_kind == 1 && (P.map_flags & 1u)) {
      mask = clamp(((curv_map[idx] - thr) / max(0.05f, 1.0f - thr)) * ctr, 0.0f, 1.0f);
    } else if (L.mask_kind == 2 && (P.map_flags & 2u)) {
      mask = clamp(((thr - ao_map[idx]) / max(0.05f, thr)) * ctr, 0.0f, 1.0f);
    } else if (L.mask_kind == 3 && (P.map_flags & 4u)) {
      mask = clamp(thick_map[idx] * ctr, 0.0f, 1.0f);
    } else if (L.mask_kind == 4 && (P.map_flags & 8u)) {
      mask = clamp(((world_up_map[idx] - thr) / max(0.05f, 1.0f - thr)) * ctr, 0.0f, 1.0f);
    } else if (L.mask_kind == 5 && (P.map_flags & 1u)) {
      float streak = 0.5f + 0.5f * sin(float(x) * 0.23f + float(li) * 1.7f);
      mask = clamp(((curv_map[idx] - thr * 0.85f) * (1.0f - 0.35f * v_norm) * (0.65f + 0.35f * streak)) * ctr, 0.0f, 1.0f);
    }
    if (L.mask_invert) mask = 1.0f - mask;

    float sr = L.base_r, sg = L.base_g, sb = L.base_b;
    float s_rgh = L.roughness, s_mtl = L.metallic, s_hgt = L.height_val;
    if (L.has_paint_rgba && (P.map_flags & 16u) && L.paint_slot >= 0 && L.paint_slot < P.num_paint_slots) {
      uint base = (uint(L.paint_slot) * n_px + idx) * 4u;
      sr = paint_rgba[base + 0]; sg = paint_rgba[base + 1]; sb = paint_rgba[base + 2];
      mask *= clamp(paint_rgba[base + 3], 0.0f, 1.0f);
    }
    if (L.has_paint_rmh && (P.map_flags & 32u) && L.paint_slot >= 0 && L.paint_slot < P.num_paint_slots) {
      uint base = (uint(L.paint_slot) * n_px + idx) * 4u;
      s_rgh = paint_rmh[base + 0]; s_mtl = paint_rmh[base + 1]; s_hgt = paint_rmh[base + 2];
    }
    float alpha = clamp(mask * L.opacity, 0.0f, 1.0f);
    if (L.blend_mode == 5) {
      float band = max(0.01f, L.height_blend_contrast);
      float hs = s_hgt + alpha, hd = hgt + (1.0f - alpha);
      float mh = max(hs, hd) - band;
      float ws = max(0.0f, hs - mh), wd = max(0.0f, hd - mh);
      alpha = (ws + wd > 1e-6f) ? (ws / (ws + wd)) : alpha;
    }
    if (alpha <= 1e-6f) continue;
    float inv_a = 1.0f - alpha;
    cr = clamp(cr * inv_a + pbr_blend_c(cr, sr, L.blend_mode) * alpha, 0.0f, 1.0f);
    cg = clamp(cg * inv_a + pbr_blend_c(cg, sg, L.blend_mode) * alpha, 0.0f, 1.0f);
    cb = clamp(cb * inv_a + pbr_blend_c(cb, sb, L.blend_mode) * alpha, 0.0f, 1.0f);
    rgh = clamp(rgh * inv_a + pbr_blend_c(rgh, s_rgh, L.blend_mode) * alpha, 0.0f, 1.0f);
    mtl = clamp(mtl * inv_a + pbr_blend_c(mtl, s_mtl, L.blend_mode) * alpha, 0.0f, 1.0f);
    hgt = clamp(hgt * inv_a + pbr_blend_c(hgt, s_hgt, L.blend_mode) * alpha, 0.0f, 1.0f);
  }
  out_color[idx * 3 + 0] = cr;
  out_color[idx * 3 + 1] = cg;
  out_color[idx * 3 + 2] = cb;
  out_rough[idx] = rgh;
  out_metal[idx] = mtl;
  out_height[idx] = hgt;
}

kernel void k_pbr_dirty_normals(
    device const int32_t *norm_tiles [[buffer(0)]],
    device const float *in_height [[buffer(1)]],
    device float *out_normal [[buffer(2)]],
    constant PbrTilesParams &P [[buffer(3)]],
    uint3 gid [[thread_position_in_grid]])
{
  int32_t ti = int32_t(gid.z);
  if (ti >= P.num_dirty_tiles) return;
  int32_t lx = int32_t(gid.x), ly = int32_t(gid.y);
  if (lx >= P.tile_size || ly >= P.tile_size) return;
  int32_t x = norm_tiles[ti * 2 + 0] * P.tile_size + lx;
  int32_t y = norm_tiles[ti * 2 + 1] * P.tile_size + ly;
  if (x < 0 || y < 0 || x >= P.res || y >= P.res) return;

  int32_t xm = max(0, x - 1), xp = min(P.res - 1, x + 1);
  int32_t ym = max(0, y - 1), yp = min(P.res - 1, y + 1);
  float str = (P.normal_strength > 0.0f) ? P.normal_strength : 2.4f;
  float dhx = (in_height[uint(y) * uint(P.res) + uint(xp)] - in_height[uint(y) * uint(P.res) + uint(xm)]) * str;
  float dhy = (in_height[uint(yp) * uint(P.res) + uint(x)] - in_height[uint(ym) * uint(P.res) + uint(x)]) * str;
  float inv_l = rsqrt(dhx * dhx + dhy * dhy + 1.0f);
  uint idx = uint(y) * uint(P.res) + uint(x);
  out_normal[idx * 3 + 0] = clamp(0.5f * (-dhx * inv_l) + 0.5f, 0.0f, 1.0f);
  out_normal[idx * 3 + 1] = clamp(0.5f * (-dhy * inv_l) + 0.5f, 0.0f, 1.0f);
  out_normal[idx * 3 + 2] = clamp(0.5f * inv_l + 0.5f, 0.0f, 1.0f);
}

/* ==================== v4.1.0 SNOW TRACKS HEIGHTFIELD KERNELS ==================== */

struct SnowStampGPU {
  float start_x, start_y, start_z, radius;
  float end_x, end_y, end_z, yaw_rad;
  float pressure, _p0, _p1, _p2;
};

struct SnowTracksParams {
  int32_t res;
  int32_t tile_size;
  int32_t num_tiles;
  int32_t num_stamps;
  int32_t has_base;
  float center_x;
  float center_y;
  float area_size;
  float wind_x;
  float wind_y;
  float refill;
  float wetness;
  float repose_scale;
};

inline float st_ss(float a, float b, float x) {
  float t = clamp((x - a) / (b - a), 0.0f, 1.0f);
  return t * t * (3.0f - 2.0f * t);
}

inline float st_hash2(int32_t x, int32_t y) {
  uint h = uint(x) * 374761393u + uint(y) * 668265263u;
  h = (h ^ (h >> 13u)) * 1274126177u;
  return float((h ^ (h >> 16u)) & 0x00FFFFFFu) / 16777216.0f;
}

inline float st_wave(float px, float py) {
  int32_t ix = int32_t(floor(px)), iy = int32_t(floor(py));
  float fx = px - float(ix), fy = py - float(iy);
  float ux = fx * fx * (3.0f - 2.0f * fx), uy = fy * fy * (3.0f - 2.0f * fy);
  float a = st_hash2(ix, iy), b = st_hash2(ix + 1, iy);
  float c = st_hash2(ix, iy + 1), d = st_hash2(ix + 1, iy + 1);
  return mix(mix(a, b, ux), mix(c, d, ux), uy) * 2.0f - 1.0f;
}

inline float st_layered(float px, float py, int32_t oct) {
  float sum = 0.0f, amp = 0.5f, freq = 1.0f;
  for (int32_t i = 0; i < oct; ++i) {
    sum += amp * st_wave(px * freq + 17.3f * float(i), py * freq + 31.7f * float(i));
    freq *= 2.03f;
    amp *= 0.5f;
  }
  return sum;
}

inline float st_boot_sole(float qx, float qy) {
  float tx = qx - 0.006f * (1.0f - qy * 6.0f);
  float ty = max(0.0f, fabs(qy - 0.062f) - 0.045f);
  float toe = sqrt(tx * tx + ty * ty) - 0.048f;
  float hy = max(0.0f, fabs(qy + 0.098f) - 0.018f);
  float heel = sqrt(qx * qx + hy * hy) - 0.036f;
  float arch = max(fabs(qx) - 0.027f, fabs(qy + 0.03f) - 0.06f);
  return min(min(toe, heel), arch);
}

kernel void k_snow_tracks_press(
    device const int32_t *tiles [[buffer(0)]],
    device const SnowStampGPU *stamps [[buffer(1)]],
    device const float *base_h [[buffer(2)]],
    device float *state_rgba [[buffer(3)]],
    constant SnowTracksParams &P [[buffer(4)]],
    uint3 gid [[thread_position_in_grid]])
{
  int32_t ti = int32_t(gid.z);
  if (ti >= P.num_tiles) return;
  int32_t lx = int32_t(gid.x), ly = int32_t(gid.y);
  if (lx >= P.tile_size || ly >= P.tile_size) return;
  int32_t x = tiles[ti * 2 + 0] * P.tile_size + lx;
  int32_t y = tiles[ti * 2 + 1] * P.tile_size + ly;
  if (x < 0 || y < 0 || x >= P.res || y >= P.res) return;

  uint idx = uint(y) * uint(P.res) + uint(x);
  float px = ((float(x) + 0.5f) / float(P.res) - 0.5f) * P.area_size + P.center_x;
  float py = ((float(y) + 0.5f) / float(P.res) - 0.5f) * P.area_size + P.center_y;
  float base = P.has_base ? base_h[idx] : 0.0f;
  float height = base + state_rgba[idx * 4 + 0];
  float comp = state_rgba[idx * 4 + 1];
  float loose = state_rgba[idx * 4 + 2];
  float wet = state_rgba[idx * 4 + 3];
  float rough = 0.30f + 1.15f * st_ss(-0.5f, 0.6f, st_layered(px * 3.6f, py * 3.6f, 3)) +
                0.30f * st_layered(px * 11.0f, py * 11.0f, 3);

  for (int32_t si = 0; si < P.num_stamps; ++si) {
    SnowStampGPU S = stamps[si];
    float radius = S.radius;
    float pres = clamp(S.pressure > 0.0f ? S.pressure : 1.0f, 0.1f, 4.0f);
    if (radius < 0.0f) {
      float cs = cos(S.yaw_rad), sn = sin(S.yaw_rad);
      float dx = px - S.start_x, dy = py - S.start_y;
      float qx = cs * dx + sn * dy, qy = -sn * dx + cs * dy;
      if (radius < -1.5f) qx = -qx;
      float edge = st_boot_sole(qx, qy) + 0.006f * st_wave(px * 13.0f, py * 13.0f) +
                   0.0012f * st_wave(px * 41.0f, py * 41.0f);
      float ahead = st_ss(0.0f, 0.16f, qy);
      float tread = 0.006f * st_ss(0.0f, 0.5f, sin(qy * 260.0f + 2.2f * fabs(qx) * 60.0f)) *
                    st_ss(0.0f, -0.010f, edge);
      float floor1 = S.start_z + tread + 0.05f * qy - 0.015f * (pres - 1.0f);
      if (edge < 0.0f && height > floor1) {
        float sink = height - floor1;
        comp = max(comp, st_ss(0.0f, 0.05f, sink) * clamp(pres, 0.5f, 1.5f));
        height = mix(height, floor1, st_ss(0.0f, -0.016f, edge));
        wet = max(wet, clamp(P.wetness + 0.25f * sink * 10.0f, 0.0f, 1.0f));
      } else if (edge < 0.13f && edge > 0.0f) {
        float outward = edge / (0.026f + 0.022f * ahead);
        float ragged = 0.25f + 0.55f * min(1.7f, rough * rough) +
                       0.7f * max(0.0f, st_layered(px * 34.0f, py * 34.0f, 2));
        ragged *= st_ss(0.13f, 0.035f, edge + 0.03f * st_layered(px * 9.0f, py * 9.0f, 2));
        height += (0.007f + 0.009f * ahead) * outward * exp(1.0f - outward) * ragged * pres;
        loose = min(1.0f, loose + 0.60f * exp(-outward * 0.7f) * ragged);
      }
      continue;
    }
    float wx = S.end_x - S.start_x, wy = S.end_y - S.start_y;
    float wlen2 = wx * wx + wy * wy;
    float along = clamp(((px - S.start_x) * wx + (py - S.start_y) * wy) / max(wlen2, 1e-9f), 0.0f, 1.0f);
    float mx = S.start_x + wx * along, my = S.start_y + wy * along, mz = S.start_z + (S.end_z - S.start_z) * along;
    float dist = sqrt((px - mx) * (px - mx) + (py - my) * (py - my));
    dist += 0.06f * st_layered(px * 3.1f, py * 3.1f, 3) * st_ss(0.45f, 0.95f, dist / max(radius, 1e-4f));
    float moved = sqrt(wlen2), dropped = max(0.0f, S.start_z - S.end_z);
    float deep = max(0.0f, base - (S.end_z - radius)) * pres;
    float rd = max(0.0f, radius - deep);
    float mouth = sqrt(max(1e-6f, radius * radius - rd * rd));
    if (dist < radius) {
      float under = mz - sqrt(max(0.0f, radius * radius - dist * dist));
      if (height > under) {
        float sink = height - under;
        comp = max(comp, 0.35f * st_ss(0.0f, 0.06f, sink) * pres);
        loose *= 0.82f;
        height = under;
        wet = max(wet, clamp(P.wetness + 0.18f * sink * 10.0f, 0.0f, 1.0f));
      }
    }
    float outward = (dist - mouth * 0.96f) / (0.012f + mouth * 0.54f);
    if (outward > 0.0f && outward < 6.0f && deep > 0.002f) {
      float pile = outward * exp(1.0f - outward) * max(0.0f, rough);
      float share = deep * moved / (2.0f * mouth) * 0.17f + dropped * 0.26f;
      height += pile * share;
      loose = min(1.0f, loose + pile * share * 40.0f);
    }
  }
  state_rgba[idx * 4 + 0] = height - base;
  state_rgba[idx * 4 + 1] = clamp(comp, 0.0f, 1.0f);
  state_rgba[idx * 4 + 2] = clamp(loose, 0.0f, 1.0f);
  state_rgba[idx * 4 + 3] = clamp(wet, 0.0f, 1.0f);
}

kernel void k_snow_tracks_slump(
    device const int32_t *tiles [[buffer(0)]],
    device const float *base_h [[buffer(1)]],
    device const float *in_state [[buffer(2)]],
    device float *out_state [[buffer(3)]],
    constant SnowTracksParams &P [[buffer(4)]],
    uint3 gid [[thread_position_in_grid]])
{
  int32_t ti = int32_t(gid.z);
  if (ti >= P.num_tiles) return;
  int32_t lx = int32_t(gid.x), ly = int32_t(gid.y);
  if (lx >= P.tile_size || ly >= P.tile_size) return;
  int32_t x = tiles[ti * 2 + 0] * P.tile_size + lx;
  int32_t y = tiles[ti * 2 + 1] * P.tile_size + ly;
  if (x < 0 || y < 0 || x >= P.res || y >= P.res) return;

  uint idx = uint(y) * uint(P.res) + uint(x);
  float cell = P.area_size / float(P.res);
  float px = ((float(x) + 0.5f) / float(P.res) - 0.5f) * P.area_size + P.center_x;
  float py = ((float(y) + 0.5f) / float(P.res) - 0.5f) * P.area_size + P.center_y;
  float h_here = (P.has_base ? base_h[idx] : 0.0f) + in_state[idx * 4 + 0];
  float c_here = in_state[idx * 4 + 1], l_here = in_state[idx * 4 + 2];
  const int32_t dx[8] = {1, -1, 0, 0, 1, -1, 1, -1};
  const int32_t dy[8] = {0, 0, 1, -1, 1, -1, -1, 1};
  const float ds[8] = {1.0f, 1.0f, 1.0f, 1.0f, 1.41421356f, 1.41421356f, 1.41421356f, 1.41421356f};
  float gained = 0.0f;
  for (int32_t k = 0; k < 8; ++k) {
    int32_t nx = clamp(x + dx[k], 0, P.res - 1), ny = clamp(y + dy[k], 0, P.res - 1);
    uint nidx = uint(ny) * uint(P.res) + uint(nx);
    float h_there = (P.has_base ? base_h[nidx] : 0.0f) + in_state[nidx * 4 + 0];
    float drop = h_there - h_here;
    float firm = max(c_here, in_state[nidx * 4 + 1]);
    float loose = st_ss(0.15f, 0.7f, max(l_here, in_state[nidx * 4 + 2])) * (1.0f - firm);
    float holds = 0.8f + 0.55f * st_ss(-0.4f, 0.4f,
        st_layered((px + float(dx[k]) * cell * 0.5f) * 3.5f + 9.0f,
                   (py + float(dy[k]) * cell * 0.5f) * 3.5f + 9.0f, 3));
    float lim = ((holds + 2.2f * firm * firm) * (1.0f - loose) + 0.72f * loose) * P.repose_scale * cell * ds[k];
    float slides = max(0.0f, fabs(drop) - lim) * 0.12f;
    gained += (drop >= 0.0f ? slides : -slides);
  }
  out_state[idx * 4 + 0] = in_state[idx * 4 + 0] + gained;
  out_state[idx * 4 + 1] = c_here;
  out_state[idx * 4 + 2] = clamp(l_here + fabs(gained) * 90.0f, 0.0f, 1.0f);
  out_state[idx * 4 + 3] = in_state[idx * 4 + 3];
}

kernel void k_snow_tracks_refill(
    device const int32_t *tiles [[buffer(0)]],
    device const float *in_state [[buffer(1)]],
    device float *out_state [[buffer(2)]],
    constant SnowTracksParams &P [[buffer(3)]],
    uint3 gid [[thread_position_in_grid]])
{
  int32_t ti = int32_t(gid.z);
  if (ti >= P.num_tiles) return;
  int32_t lx = int32_t(gid.x), ly = int32_t(gid.y);
  if (lx >= P.tile_size || ly >= P.tile_size) return;
  int32_t x = tiles[ti * 2 + 0] * P.tile_size + lx;
  int32_t y = tiles[ti * 2 + 1] * P.tile_size + ly;
  if (x < 0 || y < 0 || x >= P.res || y >= P.res) return;

  uint idx = uint(y) * uint(P.res) + uint(x);
  float cell = P.area_size / float(P.res);
  float px = ((float(x) + 0.5f) / float(P.res) - 0.5f) * P.area_size + P.center_x;
  float py = ((float(y) + 0.5f) / float(P.res) - 0.5f) * P.area_size + P.center_y;
  float tr = in_state[idx * 4 + 0], tg = in_state[idx * 4 + 1], tb = in_state[idx * 4 + 2], ta = in_state[idx * 4 + 3];
  float around = 0.0f;
  for (int32_t k = 0; k < 8; ++k) {
    float a = float(k) * 0.78539816f;
    int32_t nx = clamp(int32_t(rint(float(x) + cos(a) * 3.0f)), 0, P.res - 1);
    int32_t ny = clamp(int32_t(rint(float(y) + sin(a) * 3.0f)), 0, P.res - 1);
    around += in_state[(uint(ny) * uint(P.res) + uint(nx)) * 4 + 0] * 0.125f;
  }
  float shelter = 0.0f;
  for (int32_t s = 1; s <= 5; ++s) {
    float dp = (float(s) * 0.035f) / cell;
    int32_t nx = clamp(int32_t(rint(float(x) - P.wind_x * dp)), 0, P.res - 1);
    int32_t ny = clamp(int32_t(rint(float(y) - P.wind_y * dp)), 0, P.res - 1);
    shelter = max(shelter, in_state[(uint(ny) * uint(P.res) + uint(nx)) * 4 + 0] - tr);
  }
  float fill = P.refill * (0.35f + 5.0f * st_ss(0.0f, 0.09f, shelter)) * (1.0f + 0.6f * st_wave(px * 5.0f, py * 5.0f));
  tr = mix(tr, around, min(0.6f, P.refill * 2.4f));
  tr += (tr < 0.0f) ? min(-tr, fill * 0.085f) : -min(tr, P.refill * tr * 0.55f);
  out_state[idx * 4 + 0] = tr;
  out_state[idx * 4 + 1] = max(0.0f, tg - P.refill * 1.4f);
  out_state[idx * 4 + 2] = max(0.0f, tb - P.refill * 1.5f);
  out_state[idx * 4 + 3] = max(P.wetness, ta - P.refill * 0.8f);
}
)MSL";
