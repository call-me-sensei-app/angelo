/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Infinite-resolution procedural anisotropic micro-scratches for Blender 5.3 EEVEE Next BSL.
 * Clean-room deterministic analytic segment/arc scratch field with correlated crossing winners,
 * cross-groove pixel-footprint anti-aliasing, and canonical highlight-spread tangent H = N x S. */

#pragma once

#include "gpu_shader_material_tex_angelo_tools.bsl.hh"

struct AngeloScratchHit {
  float total_cov;
  float cov_sum;
  float2 coh_sum;
  float best_score;
  float3 win_dir;
  float win_rough;
  float win_depth;
  float win_slope;
};

float angelo_scratch_wrap_pi(float a)
{
  const float two_pi = 6.28318530718f;
  a = a - two_pi * floor((a + 3.14159265359f) / two_pi);
  return a;
}

float3 angelo_scratch_orthonormal_t0(float3 n, float3 ref_t, bool &has_ref)
{
  has_ref = false;
  if (dot(ref_t, ref_t) > 1e-8f) {
    float3 proj = ref_t - n * dot(ref_t, n);
    float l2 = dot(proj, proj);
    if (l2 > 1e-8f) {
      has_ref = true;
      return proj / sqrt(l2);
    }
  }
  float3 axis = (abs(n.z) < 0.9f) ? float3(0.0f, 0.0f, 1.0f) : float3(1.0f, 0.0f, 0.0f);
  float3 t = cross(axis, n);
  float l2 = dot(t, t);
  return (l2 > 1e-8f) ? (t / sqrt(l2)) : float3(1.0f, 0.0f, 0.0f);
}

void angelo_scratch_eval_sheet(float2 uv,
                               float3 tu,
                               float3 tv,
                               float3 n,
                               float3 t0,
                               float3 b0,
                               float plane_w,
                               int pattern,
                               float density,
                               float width_m,
                               float length_m,
                               float base_dir,
                               float spread,
                               float curvature,
                               float rough_base,
                               float px_cross,
                               int seed_i,
                               int plane_id,
                               AngeloScratchHit &hit)
{
  if (plane_w <= 0.02f || density <= 1e-4f) {
    return;
  }

  /* Pattern-tuned defaults while preserving full user socket control. */
  float spread_eff = spread;
  float curv_eff = curvature;
  float dens_eff = density;
  float w_base = width_m;
  float l_base = length_m;
  int per_cell = 1;
  bool use_arcs = false;

  if (pattern == 1) {
    /* BRUSHED_FINISH: packed parallel directional grooves + energy-conserving sub-pixel sheen. */
    dens_eff = clamp(0.35f + density * 0.65f, 0.0f, 1.0f);
    w_base = width_m * 0.90f;
    l_base = length_m * 1.35f;
    spread_eff = clamp(spread * 0.14f, 0.0f, 1.0f);

    float ca0 = cos(base_dir);
    float sa0 = sin(base_dir);
    float u_along = uv.x * ca0 + uv.y * sa0;
    float u_across = -uv.x * sa0 + uv.y * ca0;
    float pitch = max(w_base * (2.35f - 1.25f * dens_eff), 0.00004f);
    float seg_len = max(l_base * 0.65f, 0.002f);
    float subpx = angelo_ss(pitch * 0.45f, pitch * 2.2f, px_cross);

    int bix = int(floor(u_along / seg_len));
    int biy = int(floor(u_across / pitch));
    int salt = seed_i * 97 + plane_id * 31 + 17;

    if (subpx < 0.999f) {
      for (int oy = -1; oy <= 1; oy++) {
        for (int ox = -1; ox <= 1; ox++) {
          int cx = bix + ox;
          int cy = biy + oy;
          uint h0 = angelo_hash(cx * 3 + 1, cy * 5 + 2, salt);
          if (angelo_unit(h0) > dens_eff) {
            continue;
          }
          uint h1 = angelo_hash(cx + 19, cy - 13, salt + 577);
          uint h2 = angelo_hash(cx - 29, cy + 41, salt + 1291);
          float3 r1 = angelo_three(h1);
          float3 r2 = angelo_three(h2);
          float prio = 0.12f + 0.88f * angelo_unit(h1 ^ (h2 >> 3u));

          float c_along = (float(cx) + 0.15f + 0.70f * r1.x) * seg_len;
          float c_across = (float(cy) + 0.25f + 0.50f * r1.y) * pitch;
          float qa = u_along - c_along;
          float qc = u_across - c_across;
          float half_len = seg_len * (0.45f + 0.50f * r2.x);
          float t_end = abs(qa) / max(half_len, 1e-5f);
          if (t_end >= 1.0f) {
            continue;
          }
          float tilt = (r1.z - 0.5f) * 0.35f * spread_eff;
          float d_signed = qc - qa * tilt;
          float taper = sqrt(max(1.0f - t_end * t_end, 0.0f));
          float w_local = max(w_base * (0.42f + 0.38f * r2.y) * (0.35f + 0.65f * taper), 2e-6f);
          float w_eff = max(w_local, 0.5f * px_cross);
          float abs_d = abs(d_signed);
          if (abs_d >= w_eff) {
            continue;
          }
          float prof = angelo_ss(w_eff, 0.0f, abs_d);
          float cov = prof * (1.0f - subpx) * plane_w;
          if (cov <= 1e-4f) {
            continue;
          }
          float ang = base_dir + tilt;
          float3 s3 = tu * cos(ang) + tv * sin(ang);
          s3 = s3 - n * dot(s3, n);
          float sl2 = dot(s3, s3);
          if (sl2 <= 1e-8f) {
            continue;
          }
          s3 /= sqrt(sl2);

          hit.total_cov = 1.0f - (1.0f - hit.total_cov) * (1.0f - cov);
          float phi_s = atan(dot(s3, b0), dot(s3, t0));
          hit.coh_sum += float2(cos(2.0f * phi_s), sin(2.0f * phi_s)) * cov;
          hit.cov_sum += cov;

          float score = prio * angelo_ss(0.01f, 0.25f, cov);
          if (score > hit.best_score) {
            hit.best_score = score;
            hit.win_dir = s3;
            hit.win_rough = clamp(rough_base * (0.82f + 0.36f * r2.z), 0.01f, 1.0f);
            hit.win_depth = prio;
            hit.win_slope = clamp(d_signed / max(w_eff, 1e-6f), -1.0f, 1.0f) * prof * (1.0f - subpx);
          }
        }
      }
    }

    if (subpx > 0.001f) {
      float3 s_brush = tu * ca0 + tv * sa0;
      s_brush = s_brush - n * dot(s_brush, n);
      float sl2 = dot(s_brush, s_brush);
      s_brush = (sl2 > 1e-8f) ? (s_brush / sqrt(sl2)) : t0;
      float macro_pitch = max(px_cross, pitch);
      uint hm = angelo_hash(int(floor(u_along / seg_len)),
                            int(floor(u_across / macro_pitch)),
                            salt + 911);
      float r_macro = angelo_unit(hm);
      float cov_far = clamp(dens_eff * (0.68f + 0.28f * r_macro), 0.0f, 0.98f) * subpx * plane_w;
      hit.total_cov = 1.0f - (1.0f - hit.total_cov) * (1.0f - cov_far);
      float phi_s = atan(dot(s_brush, b0), dot(s_brush, t0));
      hit.coh_sum += float2(cos(2.0f * phi_s), sin(2.0f * phi_s)) * cov_far;
      hit.cov_sum += cov_far;
      float far_score = 0.35f * subpx;
      if (far_score > hit.best_score) {
        hit.best_score = far_score;
        hit.win_dir = s_brush;
        hit.win_rough = clamp(rough_base * (0.90f + 0.20f * r_macro), 0.01f, 1.0f);
        hit.win_depth = 0.5f;
        hit.win_slope = 0.0f;
      }
    }
    return;
  }

  if (pattern == 0) {
    /* FINE_WIPE: sparse fine gently curved hairlines. */
    dens_eff = clamp(density * 0.72f, 0.0f, 1.0f);
    w_base = width_m * 0.80f;
    l_base = length_m * 1.15f;
    spread_eff = clamp(spread * 0.55f, 0.0f, 1.0f);
    curv_eff = clamp(curvature * 0.60f, 0.0f, 1.0f);
    per_cell = 2;
  }
  else if (pattern == 2) {
    /* RANDOM_HANDLING: mixed omnidirectional micro-scratches. */
    dens_eff = clamp(density * 0.90f, 0.0f, 1.0f);
    spread_eff = clamp(0.55f + spread * 0.45f, 0.0f, 1.0f);
    curv_eff = clamp(curvature * 0.85f, 0.0f, 1.0f);
    per_cell = 2;
  }
  else if (pattern == 3) {
    /* CIRCULAR_POLISH: partial circular wiping arcs with varied local centers/radii. */
    dens_eff = clamp(density * 0.85f, 0.0f, 1.0f);
    curv_eff = clamp(0.35f + curvature * 0.65f, 0.15f, 1.0f);
    per_cell = 2;
    use_arcs = true;
  }

  /* Two deterministic multi-scale layers for natural primary + fine micro-scratch layering. */
  for (int layer = 0; layer < 2; layer++) {
    float l_scale = (layer == 0) ? 1.0f : 0.48f;
    float w_half = max(w_base * (layer == 0 ? 0.55f : 0.34f), 2e-6f);
    float cell_sz = max(l_base * l_scale * 1.20f, 0.0008f);
    float inv_cell = 1.0f / cell_sz;
    float2 g = uv * inv_cell;
    float2 base_cell = floor(g);
    int bix = int(base_cell.x);
    int biy = int(base_cell.y);
    int salt = seed_i * 97 + plane_id * 31 + layer * 131;

    for (int oy = -1; oy <= 1; oy++) {
      for (int ox = -1; ox <= 1; ox++) {
        int cx = bix + ox;
        int cy = biy + oy;

        for (int k = 0; k < per_cell; k++) {
          uint h0 = angelo_hash(cx * 3 + k, cy * 5 + layer, salt);
          float spawn = angelo_unit(h0);
          float layer_dens = (layer == 0) ? dens_eff : clamp(dens_eff * 0.80f, 0.0f, 1.0f);
          if (spawn > layer_dens) {
            continue;
          }
          uint h1 = angelo_hash(cx + 19 * k + 7, cy - 13 * layer + 11, salt + 577);
          uint h2 = angelo_hash(cx - 29 * k + 3, cy + 41 * layer - 5, salt + 1291);
          float3 r1 = angelo_three(h1);
          float3 r2 = angelo_three(h2);

          float prio = 0.08f + 0.92f * angelo_unit(h1 ^ (h2 >> 3u));
          float2 center = (float2(float(cx), float(cy)) + float2(0.15f + 0.70f * r1.x, 0.15f + 0.70f * r1.y)) *
                          cell_sz;
          float2 q = uv - center;

          float d_signed = 1e6f;
          float t_end = 2.0f;
          float2 dir_2d = float2(1.0f, 0.0f);

          if (use_arcs) {
            /* Partial circular wiping arc with varied radius inside bounded support <= 0.88 * cell_sz. */
            float rad = cell_sz * (0.28f + 0.56f * r1.z);
            float r_loc = length(q);
            d_signed = r_loc - rad;
            if (abs(d_signed) < (w_half + px_cross) * 2.5f && r_loc > 1e-6f) {
              float phi = atan(q.y, q.x);
              float phi0 = base_dir + (r2.x - 0.5f) * 6.28318530718f;
              float half_sweep = (0.25f + 0.85f * curv_eff) * (0.45f + 0.55f * r2.y);
              float dphi = angelo_scratch_wrap_pi(phi - phi0);
              t_end = abs(dphi) / max(half_sweep, 0.08f);
              dir_2d = float2(-q.y / r_loc, q.x / r_loc);
            }
          }
          else {
            /* Finite straight or gently curved scratch segment, strictly <= 0.85 * cell_sz half-length. */
            float ang = base_dir + (r1.z - 0.5f) * 3.14159265359f * spread_eff;
            float ca = cos(ang);
            float sa = sin(ang);
            float along = q.x * ca + q.y * sa;
            float across = -q.x * sa + q.y * ca;
            float half_len = cell_sz * (0.22f + 0.58f * r2.x);
            t_end = abs(along) / max(half_len, 1e-5f);
            if (t_end < 1.0f) {
              float bend_k = (r2.y - 0.5f) * 0.48f * curv_eff / max(half_len, 1e-5f);
              float bend = bend_k * (along * along - 0.3333333f * half_len * half_len);
              d_signed = across - bend;
              float slope = 2.0f * bend_k * along;
              float inv_sl = 1.0f / sqrt(1.0f + slope * slope);
              float2 local_t = float2(inv_sl, slope * inv_sl);
              dir_2d = float2(local_t.x * ca - local_t.y * sa, local_t.x * sa + local_t.y * ca);
            }
          }

          if (t_end >= 1.0f) {
            continue;
          }

          /* Natural tapered ends + energy-conserving analytical cross-groove footprint anti-aliasing. */
          float taper = sqrt(max(1.0f - t_end * t_end, 0.0f));
          float w_local = w_half * (0.25f + 0.75f * taper);
          float w_eff = max(w_local, 0.5f * px_cross);
          float abs_d = abs(d_signed);
          if (abs_d >= w_eff) {
            continue;
          }

          float profile = angelo_ss(w_eff, 0.0f, abs_d);
          float energy = min(1.0f, w_local / max(0.5f * px_cross, 1e-6f));
          float cov = profile * energy * plane_w;
          if (cov <= 1e-4f) {
            continue;
          }

          float3 s3 = tu * dir_2d.x + tv * dir_2d.y;
          s3 = s3 - n * dot(s3, n);
          float sl2 = dot(s3, s3);
          if (sl2 <= 1e-8f) {
            continue;
          }
          s3 /= sqrt(sl2);

          hit.total_cov = 1.0f - (1.0f - hit.total_cov) * (1.0f - cov);
          float phi_s = atan(dot(s3, b0), dot(s3, t0));
          hit.coh_sum += float2(cos(2.0f * phi_s), sin(2.0f * phi_s)) * cov;
          hit.cov_sum += cov;

          /* Correlated crossing winner: priority dominates resolved crossings without averaging angles. */
          float score = prio * angelo_ss(0.01f, 0.25f, cov);
          if (score > hit.best_score) {
            hit.best_score = score;
            hit.win_dir = s3;
            hit.win_rough = clamp(rough_base * (0.78f + 0.44f * r2.z), 0.01f, 1.0f);
            hit.win_depth = prio;
            hit.win_slope = clamp(d_signed / max(w_eff, 1e-6f), -1.0f, 1.0f) * profile * energy;
          }
        }
      }
    }
  }
}

[[node]]
void node_tex_angelo_scratches(float3 coordinates,
                               float3 normal_in,
                               float3 ref_tangent_in,
                               float scale,
                               float density,
                               float width_m,
                               float length_m,
                               float direction,
                               float spread,
                               float curvature,
                               float roughness_in,
                               float anisotropy_in,
                               float relief_in,
                               float seed,
                               float min_footprint,
                               float pattern_f,
                               [[resource_table]] KernelGlobals &kg,
                               const ShadingData &sd,
                               float &out_mask,
                               float &out_anisotropic,
                               float3 &out_tangent,
                               float &out_rotation,
                               float &out_roughness,
                               float &out_depth_order,
                               float3 &out_normal,
                               float3 &out_scratch_dir)
{
  float sc = max(abs(scale), 1e-4f);
  float3 sp = coordinates * sc;
  float px = angelo_px_footprint(sp, max(min_footprint, 1e-5f), kg);
  float3 n = (dot(normal_in, normal_in) > 1e-8f) ? normalize(normal_in) : normalize(sd.N);

  bool has_ref = false;
  float3 t0 = angelo_scratch_orthonormal_t0(n, ref_tangent_in, has_ref);
  float3 b0 = normalize(cross(n, t0));

  int pat = clamp(int(pattern_f + 0.5f), 0, 4);
  float dens = clamp(density, 0.0f, 1.0f);
  float w_m = clamp(width_m, 1e-5f, 0.05f);
  float l_m = clamp(length_m, 0.0005f, 2.0f);
  float spr = clamp(spread, 0.0f, 1.0f);
  float curv = clamp(curvature, 0.0f, 1.0f);
  float r_in = clamp(roughness_in, 0.01f, 1.0f);
  float aniso_in = clamp(anisotropy_in, 0.0f, 1.0f);
  float rel_in = clamp(relief_in, 0.0f, 1.0f);
  int seed_i = max(int(seed + 0.5f), 0);

  AngeloScratchHit hit;
  hit.total_cov = 0.0f;
  hit.cov_sum = 0.0f;
  hit.coh_sum = float2(0.0f, 0.0f);
  hit.best_score = -1.0f;
  hit.win_dir = normalize(t0 * cos(direction) + b0 * sin(direction));
  hit.win_rough = r_in;
  hit.win_depth = 0.0f;
  hit.win_slope = 0.0f;

  float pole_keep = 1.0f;

  if (pat == 4) {
    /* TURNED_METAL: concentric radial lathe grooves around Z axis with smooth pole fade. */
    float r_xy = length(float2(sp.x, sp.y));
    pole_keep = angelo_ss(0.002f, 0.025f, r_xy);
    float ring_pitch = max(w_m * 3.2f, 0.00015f);
    float r_idx_f = r_xy / ring_pitch;
    int r_idx = int(floor(r_idx_f));
    float frac_r = r_idx_f - float(r_idx) - 0.5f;
    float phi = atan(sp.y, sp.x);
    uint h0 = angelo_hash(r_idx, seed_i, 7919);
    float3 rnd = angelo_three(h0);
    float ring_keep = (rnd.x <= clamp(0.25f + 0.75f * dens, 0.0f, 1.0f)) ? 1.0f : 0.0f;
    float d_signed = (frac_r + (rnd.y - 0.5f) * 0.25f) * ring_pitch;
    float w_local = max(w_m * (0.45f + 0.35f * rnd.z), 2e-6f);
    float w_eff = max(w_local, 0.5f * px);
    float prof = angelo_ss(w_eff, 0.0f, abs(d_signed));
    float subpx = angelo_ss(ring_pitch * 0.45f, ring_pitch * 2.2f, px);
    float cov = mix(prof * ring_keep, clamp(0.50f + 0.45f * dens, 0.0f, 0.98f), subpx) * pole_keep;

    float3 s3 = float3(-sin(phi), cos(phi), 0.0f);
    s3 = s3 - n * dot(s3, n);
    float sl2 = dot(s3, s3);
    s3 = (sl2 > 1e-8f) ? (s3 / sqrt(sl2)) : t0;

    hit.total_cov = cov;
    hit.cov_sum = cov;
    float phi_s = atan(dot(s3, b0), dot(s3, t0));
    hit.coh_sum = float2(cos(2.0f * phi_s), sin(2.0f * phi_s)) * cov;
    hit.best_score = (cov > 1e-4f) ? 1.0f : -1.0f;
    hit.win_dir = s3;
    hit.win_rough = clamp(r_in * (0.85f + 0.30f * rnd.z), 0.01f, 1.0f);
    hit.win_depth = (cov > 1e-4f) ? (0.2f + 0.8f * rnd.x) : 0.0f;
    hit.win_slope = clamp(d_signed / max(w_eff, 1e-6f), -1.0f, 1.0f) * prof * (1.0f - subpx);
  }
  else if (has_ref) {
    /* Explicit 2D UV / tangent-sheet mode: single distortion-free sheet aligned to (T0, B0). */
    angelo_scratch_eval_sheet(float2(sp.x, sp.y),
                              t0,
                              b0,
                              n,
                              t0,
                              b0,
                              1.0f,
                              pat,
                              dens,
                              w_m,
                              l_m,
                              direction,
                              spr,
                              curv,
                              r_in,
                              px,
                              seed_i,
                              0,
                              hit);
  }
  else {
    /* UV-free 3D object/rest mode: smooth triplanar tournament (no tangent-averaging blur!). */
    float3 an = abs(n);
    float3 pw = an * an * an * an;
    float psum = max(pw.x + pw.y + pw.z, 1e-6f);
    pw /= psum;

    /* Z-face (XY plane) */
    angelo_scratch_eval_sheet(float2(sp.x, sp.y),
                              float3(1.0f, 0.0f, 0.0f),
                              float3(0.0f, 1.0f, 0.0f),
                              n,
                              t0,
                              b0,
                              pw.z,
                              pat,
                              dens,
                              w_m,
                              l_m,
                              direction,
                              spr,
                              curv,
                              r_in,
                              px,
                              seed_i,
                              0,
                              hit);
    /* Y-face (XZ plane) */
    angelo_scratch_eval_sheet(float2(sp.x, sp.z),
                              float3(1.0f, 0.0f, 0.0f),
                              float3(0.0f, 0.0f, 1.0f),
                              n,
                              t0,
                              b0,
                              pw.y,
                              pat,
                              dens,
                              w_m,
                              l_m,
                              direction,
                              spr,
                              curv,
                              r_in,
                              px,
                              seed_i,
                              1,
                              hit);
    /* X-face (YZ plane) */
    angelo_scratch_eval_sheet(float2(sp.y, sp.z),
                              float3(0.0f, 1.0f, 0.0f),
                              float3(0.0f, 0.0f, 1.0f),
                              n,
                              t0,
                              b0,
                              pw.x,
                              pat,
                              dens,
                              w_m,
                              l_m,
                              direction,
                              spr,
                              curv,
                              r_in,
                              px,
                              seed_i,
                              2,
                              hit);
  }

  float mask = clamp(hit.total_cov, 0.0f, 1.0f);
  float coh = (hit.cov_sum > 1e-5f) ? clamp(length(hit.coh_sum) / hit.cov_sum, 0.0f, 1.0f) : 1.0f;
  float3 s_dir = normalize(hit.win_dir - n * dot(hit.win_dir, n));
  /* Canonical Principled BSDF highlight-spread tangent H = normalize(N x S) (perpendicular to groove S). */
  float3 h_tan = cross(n, s_dir);
  float hl2 = dot(h_tan, h_tan);
  h_tan = (hl2 > 1e-8f) ? (h_tan / sqrt(hl2)) : b0;

  float rot_rad = atan(dot(h_tan, b0), dot(h_tan, t0));
  float rot_turn = rot_rad / 6.28318530718f;
  rot_turn = rot_turn - floor(rot_turn);

  float aniso_out = clamp(aniso_in * mask * mix(0.35f, 1.0f, coh) * pole_keep, 0.0f, 1.0f);
  float3 n_out = normalize(n + h_tan * (hit.win_slope * rel_in * 0.45f));

  out_mask = mask;
  out_anisotropic = aniso_out;
  out_tangent = h_tan;
  out_rotation = rot_turn;
  out_roughness = (hit.best_score > -0.5f) ? hit.win_rough : r_in;
  out_depth_order = (hit.best_score > -0.5f) ? hit.win_depth : 0.0f;
  out_normal = n_out;
  out_scratch_dir = s_dir;
}
