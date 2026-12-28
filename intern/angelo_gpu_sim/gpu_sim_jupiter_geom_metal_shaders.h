/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * Metal Shading Language (MSL) compute shaders for Angelo v4.0.0 Jupitershot Geometry/Physics:
 *  - k_jupiter_xpbd_predict: Symplectic velocity + gravity integration
 *  - k_jupiter_xpbd_zero_lambda: Per-substep Lagrange multiplier reset
 *  - k_jupiter_xpbd_solve_color: Race-free graph-colored compliant XPBD distance projection
 *  - k_jupiter_xpbd_floor_vel: Differentiable floor contact projection + velocity update
 *
 * (JUPITER-05 live Metal MSL JIT kernels are synthesized per-program and compiled live via
 *  MTLDevice newLibraryWithSource in gpu_sim_jupiter_geom_metal.mm.)
 */

#pragma once

static const char *kAngeloJupiterGeomMSL = R"MSL(
#include <metal_stdlib>
using namespace metal;

struct JupiterXpbdParams {
  int num_verts;
  int num_edges;
  int color_offset;
  int color_count;
  float h;
  float inv_h;
  float alpha_tilde;
  float gravity_z;
  float floor_z;
  float damp_fac;
};

kernel void k_jupiter_xpbd_predict(
    device float *pos [[buffer(0)]],
    device float *prev_pos [[buffer(1)]],
    device float *vel [[buffer(2)]],
    device const float *inv_mass [[buffer(3)]],
    constant JupiterXpbdParams &P [[buffer(4)]],
    uint gid [[thread_position_in_grid]])
{
  int v = int(gid);
  if (v >= P.num_verts) {
    return;
  }
  int b = v * 3;
  float px = pos[b + 0];
  float py = pos[b + 1];
  float pz = pos[b + 2];
  prev_pos[b + 0] = px;
  prev_pos[b + 1] = py;
  prev_pos[b + 2] = pz;

  float w = inv_mass[v];
  if (w > 0.0f) {
    float vx = vel[b + 0] * P.damp_fac;
    float vy = vel[b + 1] * P.damp_fac;
    float vz = vel[b + 2] * P.damp_fac + P.gravity_z * P.h;
    vel[b + 0] = vx;
    vel[b + 1] = vy;
    vel[b + 2] = vz;
    pos[b + 0] = px + P.h * vx;
    pos[b + 1] = py + P.h * vy;
    pos[b + 2] = pz + P.h * vz;
  }
  else {
    vel[b + 0] = 0.0f;
    vel[b + 1] = 0.0f;
    vel[b + 2] = 0.0f;
  }
}

kernel void k_jupiter_xpbd_zero_lambda(
    device float *lambdas [[buffer(0)]],
    constant JupiterXpbdParams &P [[buffer(1)]],
    uint gid [[thread_position_in_grid]])
{
  int e = int(gid);
  if (e < P.num_edges) {
    lambdas[e] = 0.0f;
  }
}

kernel void k_jupiter_xpbd_solve_color(
    device float *pos [[buffer(0)]],
    device const float *inv_mass [[buffer(1)]],
    device const int *edge_ij [[buffer(2)]],
    device const float *edge_rest [[buffer(3)]],
    device float *lambdas [[buffer(4)]],
    constant JupiterXpbdParams &P [[buffer(5)]],
    uint gid [[thread_position_in_grid]])
{
  int local_e = int(gid);
  if (local_e >= P.color_count) {
    return;
  }
  int e = P.color_offset + local_e;
  int i = edge_ij[e * 2 + 0];
  int j = edge_ij[e * 2 + 1];
  if (i < 0 || j < 0 || i >= P.num_verts || j >= P.num_verts || i == j) {
    return;
  }
  float wi = max(inv_mass[i], 0.0f);
  float wj = max(inv_mass[j], 0.0f);
  float wsum = wi + wj;
  if (wsum <= 0.0f) {
    return;
  }

  int bi = i * 3;
  int bj = j * 3;
  float dx = pos[bi + 0] - pos[bj + 0];
  float dy = pos[bi + 1] - pos[bj + 1];
  float dz = pos[bi + 2] - pos[bj + 2];
  float dist = sqrt(dx * dx + dy * dy + dz * dz + 1e-16f);
  float inv_d = 1.0f / dist;
  float nx = dx * inv_d;
  float ny = dy * inv_d;
  float nz = dz * inv_d;

  float C = dist - edge_rest[e];
  float denom = wsum + P.alpha_tilde;
  float lam = lambdas[e];
  float dlam = (-C - P.alpha_tilde * lam) / denom;
  lambdas[e] = lam + dlam;

  if (wi > 0.0f) {
    float s = wi * dlam;
    pos[bi + 0] += s * nx;
    pos[bi + 1] += s * ny;
    pos[bi + 2] += s * nz;
  }
  if (wj > 0.0f) {
    float s = wj * dlam;
    pos[bj + 0] -= s * nx;
    pos[bj + 1] -= s * ny;
    pos[bj + 2] -= s * nz;
  }
}

kernel void k_jupiter_xpbd_floor_vel(
    device float *pos [[buffer(0)]],
    device const float *prev_pos [[buffer(1)]],
    device float *vel [[buffer(2)]],
    device const float *inv_mass [[buffer(3)]],
    constant JupiterXpbdParams &P [[buffer(4)]],
    uint gid [[thread_position_in_grid]])
{
  int v = int(gid);
  if (v >= P.num_verts) {
    return;
  }
  int b = v * 3;
  if (inv_mass[v] > 0.0f) {
    float pz = pos[b + 2];
    if (pz < P.floor_z) {
      pz = P.floor_z;
      pos[b + 2] = pz;
    }
    vel[b + 0] = (pos[b + 0] - prev_pos[b + 0]) * P.inv_h;
    vel[b + 1] = (pos[b + 1] - prev_pos[b + 1]) * P.inv_h;
    vel[b + 2] = (pz - prev_pos[b + 2]) * P.inv_h;
  }
  else {
    vel[b + 0] = 0.0f;
    vel[b + 1] = 0.0f;
    vel[b + 2] = 0.0f;
  }
}
)MSL";
