/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Infinite-resolution procedural anisotropic micro-scratches for Cycles SVM
 * (CPU, Metal, CUDA, HIP, oneAPI). Clean-room math identical to BSL & OSL. */

#pragma once

#include "kernel/svm/angelo_tools.h"

CCL_NAMESPACE_BEGIN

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

ccl_device_inline float angelo_scratch_wrap_pi(float a)
{
  const float two_pi = 6.28318530718f;
  return a - two_pi * floorf((a + 3.14159265359f) / two_pi);
}

ccl_device_inline float3 angelo_scratch_orthonormal_t0(const float3 n,
                                                       const float3 ref_t,
                                                       ccl_private bool *has_ref)
{
  *has_ref = false;
  if (dot(ref_t, ref_t) > 1e-8f) {
    const float3 proj = ref_t - n * dot(ref_t, n);
    const float l2 = dot(proj, proj);
    if (l2 > 1e-8f) {
      *has_ref = true;
      return proj / sqrtf(l2);
    }
  }
  const float3 axis = (fabsf(n.z) < 0.9f) ? make_float3(0.0f, 0.0f, 1.0f) :
                                            make_float3(1.0f, 0.0f, 0.0f);
  const float3 t = cross(axis, n);
  const float l2 = dot(t, t);
  return (l2 > 1e-8f) ? (t / sqrtf(l2)) : make_float3(1.0f, 0.0f, 0.0f);
}

ccl_device void angelo_scratch_eval_sheet(const float2 uv,
                                          const float3 tu,
                                          const float3 tv,
                                          const float3 n,
                                          const float3 t0,
                                          const float3 b0,
                                          const float plane_w,
                                          const int pattern,
                                          const float density,
                                          const float width_m,
                                          const float length_m,
                                          const float base_dir,
                                          const float spread,
                                          const float curvature,
                                          const float rough_base,
                                          const float px_cross,
                                          const int seed_i,
                                          const int plane_id,
                                          ccl_private AngeloScratchHit *hit)
{
  if (plane_w <= 0.02f || density <= 1e-4f) {
    return;
  }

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

    const float ca0 = cosf(base_dir);
    const float sa0 = sinf(base_dir);
    const float u_along = uv.x * ca0 + uv.y * sa0;
    const float u_across = -uv.x * sa0 + uv.y * ca0;
    const float pitch = fmaxf(w_base * (2.35f - 1.25f * dens_eff), 0.00004f);
    const float seg_len = fmaxf(l_base * 0.65f, 0.002f);
    const float subpx = angelo_ss(pitch * 0.45f, pitch * 2.2f, px_cross);

    const int bix = int(floorf(u_along / seg_len));
    const int biy = int(floorf(u_across / pitch));
    const int salt = seed_i * 97 + plane_id * 31 + 17;

    if (subpx < 0.999f) {
      for (int oy = -1; oy <= 1; oy++) {
        for (int ox = -1; ox <= 1; ox++) {
          const int cx = bix + ox;
          const int cy = biy + oy;
          const uint h0 = angelo_hash(cx * 3 + 1, cy * 5 + 2, salt);
          if (angelo_unit(h0) > dens_eff) {
            continue;
          }
          const uint h1 = angelo_hash(cx + 19, cy - 13, salt + 577);
          const uint h2 = angelo_hash(cx - 29, cy + 41, salt + 1291);
          const float3 r1 = angelo_three(h1);
          const float3 r2 = angelo_three(h2);
          const float prio = 0.12f + 0.88f * angelo_unit(h1 ^ (h2 >> 3u));

          const float c_along = (float(cx) + 0.15f + 0.70f * r1.x) * seg_len;
          const float c_across = (float(cy) + 0.25f + 0.50f * r1.y) * pitch;
          const float qa = u_along - c_along;
          const float qc = u_across - c_across;
          const float half_len = seg_len * (0.45f + 0.50f * r2.x);
          const float t_end = fabsf(qa) / fmaxf(half_len, 1e-5f);
          if (t_end >= 1.0f) {
            continue;
          }
          const float tilt = (r1.z - 0.5f) * 0.35f * spread_eff;
          const float d_signed = qc - qa * tilt;
          const float taper = sqrtf(fmaxf(1.0f - t_end * t_end, 0.0f));
          const float w_local = fmaxf(w_base * (0.42f + 0.38f * r2.y) * (0.35f + 0.65f * taper), 2e-6f);
          const float w_eff = fmaxf(w_local, 0.5f * px_cross);
          const float abs_d = fabsf(d_signed);
          if (abs_d >= w_eff) {
            continue;
          }
          const float prof = angelo_ss(w_eff, 0.0f, abs_d);
          const float cov = prof * (1.0f - subpx) * plane_w;
          if (cov <= 1e-4f) {
            continue;
          }
          const float ang = base_dir + tilt;
          float3 s3 = tu * cosf(ang) + tv * sinf(ang);
          s3 = s3 - n * dot(s3, n);
          const float sl2 = dot(s3, s3);
          if (sl2 <= 1e-8f) {
            continue;
          }
          s3 /= sqrtf(sl2);

          hit->total_cov = 1.0f - (1.0f - hit->total_cov) * (1.0f - cov);
          const float phi_s = atan2f(dot(s3, b0), dot(s3, t0));
          hit->coh_sum += make_float2(cosf(2.0f * phi_s), sinf(2.0f * phi_s)) * cov;
          hit->cov_sum += cov;

          const float score = prio * angelo_ss(0.01f, 0.25f, cov);
          if (score > hit->best_score) {
            hit->best_score = score;
            hit->win_dir = s3;
            hit->win_rough = clamp(rough_base * (0.82f + 0.36f * r2.z), 0.01f, 1.0f);
            hit->win_depth = prio;
            hit->win_slope = clamp(d_signed / fmaxf(w_eff, 1e-6f), -1.0f, 1.0f) * prof * (1.0f - subpx);
          }
        }
      }
    }

    if (subpx > 0.001f) {
      float3 s_brush = tu * ca0 + tv * sa0;
      s_brush = s_brush - n * dot(s_brush, n);
      const float sl2 = dot(s_brush, s_brush);
      s_brush = (sl2 > 1e-8f) ? (s_brush / sqrtf(sl2)) : t0;
      const float macro_pitch = fmaxf(px_cross, pitch);
      const uint hm = angelo_hash(int(floorf(u_along / seg_len)),
                                  int(floorf(u_across / macro_pitch)),
                                  salt + 911);
      const float r_macro = angelo_unit(hm);
      const float cov_far = clamp(dens_eff * (0.68f + 0.28f * r_macro), 0.0f, 0.98f) * subpx * plane_w;
      hit->total_cov = 1.0f - (1.0f - hit->total_cov) * (1.0f - cov_far);
      const float phi_s = atan2f(dot(s_brush, b0), dot(s_brush, t0));
      hit->coh_sum += make_float2(cosf(2.0f * phi_s), sinf(2.0f * phi_s)) * cov_far;
      hit->cov_sum += cov_far;
      const float far_score = 0.35f * subpx;
      if (far_score > hit->best_score) {
        hit->best_score = far_score;
        hit->win_dir = s_brush;
        hit->win_rough = clamp(rough_base * (0.90f + 0.20f * r_macro), 0.01f, 1.0f);
        hit->win_depth = 0.5f;
        hit->win_slope = 0.0f;
      }
    }
    return;
  }

  if (pattern == 0) {
    dens_eff = clamp(density * 0.72f, 0.0f, 1.0f);
    w_base = width_m * 0.80f;
    l_base = length_m * 1.15f;
    spread_eff = clamp(spread * 0.55f, 0.0f, 1.0f);
    curv_eff = clamp(curvature * 0.60f, 0.0f, 1.0f);
    per_cell = 2;
  }
  else if (pattern == 2) {
    dens_eff = clamp(density * 0.90f, 0.0f, 1.0f);
    spread_eff = clamp(0.55f + spread * 0.45f, 0.0f, 1.0f);
    curv_eff = clamp(curvature * 0.85f, 0.0f, 1.0f);
    per_cell = 2;
  }
  else if (pattern == 3) {
    dens_eff = clamp(density * 0.85f, 0.0f, 1.0f);
    curv_eff = clamp(0.35f + curvature * 0.65f, 0.15f, 1.0f);
    per_cell = 2;
    use_arcs = true;
  }

  for (int layer = 0; layer < 2; layer++) {
    const float l_scale = (layer == 0) ? 1.0f : 0.48f;
    const float w_half = fmaxf(w_base * (layer == 0 ? 0.55f : 0.34f), 2e-6f);
    const float cell_sz = fmaxf(l_base * l_scale * 1.20f, 0.0008f);
    const float inv_cell = 1.0f / cell_sz;
    const float2 g = uv * inv_cell;
    const int bix = int(floorf(g.x));
    const int biy = int(floorf(g.y));
    const int salt = seed_i * 97 + plane_id * 31 + layer * 131;

    for (int oy = -1; oy <= 1; oy++) {
      for (int ox = -1; ox <= 1; ox++) {
        const int cx = bix + ox;
        const int cy = biy + oy;

        for (int k = 0; k < per_cell; k++) {
          const uint h0 = angelo_hash(cx * 3 + k, cy * 5 + layer, salt);
          const float spawn = angelo_unit(h0);
          const float layer_dens = (layer == 0) ? dens_eff : clamp(dens_eff * 0.80f, 0.0f, 1.0f);
          if (spawn > layer_dens) {
            continue;
          }
          const uint h1 = angelo_hash(cx + 19 * k + 7, cy - 13 * layer + 11, salt + 577);
          const uint h2 = angelo_hash(cx - 29 * k + 3, cy + 41 * layer - 5, salt + 1291);
          const float3 r1 = angelo_three(h1);
          const float3 r2 = angelo_three(h2);

          const float prio = 0.08f + 0.92f * angelo_unit(h1 ^ (h2 >> 3u));
          const float2 center = make_float2(float(cx) + 0.15f + 0.70f * r1.x,
                                            float(cy) + 0.15f + 0.70f * r1.y) *
                                cell_sz;
          const float2 q = uv - center;

          float d_signed = 1e6f;
          float t_end = 2.0f;
          float2 dir_2d = make_float2(1.0f, 0.0f);

          if (use_arcs) {
            const float rad = cell_sz * (0.28f + 0.56f * r1.z);
            const float r_loc = len(q);
            d_signed = r_loc - rad;
            if (fabsf(d_signed) < (w_half + px_cross) * 2.5f && r_loc > 1e-6f) {
              const float phi = atan2f(q.y, q.x);
              const float phi0 = base_dir + (r2.x - 0.5f) * 6.28318530718f;
              const float half_sweep = (0.25f + 0.85f * curv_eff) * (0.45f + 0.55f * r2.y);
              const float dphi = angelo_scratch_wrap_pi(phi - phi0);
              t_end = fabsf(dphi) / fmaxf(half_sweep, 0.08f);
              dir_2d = make_float2(-q.y / r_loc, q.x / r_loc);
            }
          }
          else {
            const float ang = base_dir + (r1.z - 0.5f) * 3.14159265359f * spread_eff;
            const float ca = cosf(ang);
            const float sa = sinf(ang);
            const float along = q.x * ca + q.y * sa;
            const float across = -q.x * sa + q.y * ca;
            const float half_len = cell_sz * (0.22f + 0.58f * r2.x);
            t_end = fabsf(along) / fmaxf(half_len, 1e-5f);
            if (t_end < 1.0f) {
              const float bend_k = (r2.y - 0.5f) * 0.48f * curv_eff / fmaxf(half_len, 1e-5f);
              const float bend = bend_k * (along * along - 0.3333333f * half_len * half_len);
              d_signed = across - bend;
              const float slope = 2.0f * bend_k * along;
              const float inv_sl = 1.0f / sqrtf(1.0f + slope * slope);
              const float2 local_t = make_float2(inv_sl, slope * inv_sl);
              dir_2d = make_float2(local_t.x * ca - local_t.y * sa,
                                   local_t.x * sa + local_t.y * ca);
            }
          }

          if (t_end >= 1.0f) {
            continue;
          }

          const float taper = sqrtf(fmaxf(1.0f - t_end * t_end, 0.0f));
          const float w_local = w_half * (0.25f + 0.75f * taper);
          const float w_eff = fmaxf(w_local, 0.5f * px_cross);
          const float abs_d = fabsf(d_signed);
          if (abs_d >= w_eff) {
            continue;
          }

          const float profile = angelo_ss(w_eff, 0.0f, abs_d);
          const float energy = fminf(1.0f, w_local / fmaxf(0.5f * px_cross, 1e-6f));
          const float cov = profile * energy * plane_w;
          if (cov <= 1e-4f) {
            continue;
          }

          float3 s3 = tu * dir_2d.x + tv * dir_2d.y;
          s3 = s3 - n * dot(s3, n);
          const float sl2 = dot(s3, s3);
          if (sl2 <= 1e-8f) {
            continue;
          }
          s3 /= sqrtf(sl2);

          hit->total_cov = 1.0f - (1.0f - hit->total_cov) * (1.0f - cov);
          const float phi_s = atan2f(dot(s3, b0), dot(s3, t0));
          hit->coh_sum += make_float2(cosf(2.0f * phi_s), sinf(2.0f * phi_s)) * cov;
          hit->cov_sum += cov;

          const float score = prio * angelo_ss(0.01f, 0.25f, cov);
          if (score > hit->best_score) {
            hit->best_score = score;
            hit->win_dir = s3;
            hit->win_rough = clamp(rough_base * (0.78f + 0.44f * r2.z), 0.01f, 1.0f);
            hit->win_depth = prio;
            hit->win_slope = clamp(d_signed / fmaxf(w_eff, 1e-6f), -1.0f, 1.0f) * profile * energy;
          }
        }
      }
    }
  }
}

ccl_device_noinline void svm_node_tex_angelo_scratches(
    const ccl_private ShaderData *sd,
    const uint32_t path_flag,
    ccl_private float *ccl_restrict stack,
    const ccl_global SVMNodeTexAngeloScratches &ccl_restrict node)
{
  const float3 co = stack_load_float3(stack, node.coordinates);
  const float3 n_in = stack_load(stack, node.normal);
  const float3 ref_t_in = stack_load(stack, node.ref_tangent);
  const float sc = fmaxf(fabsf(stack_load(stack, node.scale)), 1e-4f);
  const float dens = clamp(stack_load(stack, node.density), 0.0f, 1.0f);
  const float w_m = clamp(stack_load(stack, node.width), 1e-5f, 0.05f);
  const float l_m = clamp(stack_load(stack, node.length), 0.0005f, 2.0f);
  const float dir_rad = stack_load(stack, node.direction);
  const float spr = clamp(stack_load(stack, node.spread), 0.0f, 1.0f);
  const float curv = clamp(stack_load(stack, node.curvature), 0.0f, 1.0f);
  const float r_in = clamp(stack_load(stack, node.roughness), 0.01f, 1.0f);
  const float aniso_in = clamp(stack_load(stack, node.anisotropy), 0.0f, 1.0f);
  const float rel_in = clamp(stack_load(stack, node.relief), 0.0f, 1.0f);
  const int seed_i = max(int(stack_load(stack, node.seed) + 0.5f), 0);
  const float min_fp = fmaxf(stack_load(stack, node.min_footprint), 1e-5f);
  const int pat = clamp(node.pattern, 0, 4);

  const float3 sp = co * sc;
  const float px = angelo_svm_px(sd, path_flag, sc, min_fp);
  const float3 n = (dot(n_in, n_in) > 1e-8f) ? normalize(n_in) : sd->N;

  bool has_ref = false;
  const float3 t0 = angelo_scratch_orthonormal_t0(n, ref_t_in, &has_ref);
  const float3 b0 = normalize(cross(n, t0));

  AngeloScratchHit hit;
  hit.total_cov = 0.0f;
  hit.cov_sum = 0.0f;
  hit.coh_sum = make_float2(0.0f, 0.0f);
  hit.best_score = -1.0f;
  hit.win_dir = normalize(t0 * cosf(dir_rad) + b0 * sinf(dir_rad));
  hit.win_rough = r_in;
  hit.win_depth = 0.0f;
  hit.win_slope = 0.0f;

  float pole_keep = 1.0f;

  if (pat == 4) {
    const float r_xy = sqrtf(sp.x * sp.x + sp.y * sp.y);
    pole_keep = angelo_ss(0.002f, 0.025f, r_xy);
    const float ring_pitch = fmaxf(w_m * 3.2f, 0.00015f);
    const float r_idx_f = r_xy / ring_pitch;
    const int r_idx = int(floorf(r_idx_f));
    const float frac_r = r_idx_f - float(r_idx) - 0.5f;
    const float phi = atan2f(sp.y, sp.x);
    const uint h0 = angelo_hash(r_idx, seed_i, 7919);
    const float3 rnd = angelo_three(h0);
    const float ring_keep = (rnd.x <= clamp(0.25f + 0.75f * dens, 0.0f, 1.0f)) ? 1.0f : 0.0f;
    const float d_signed = (frac_r + (rnd.y - 0.5f) * 0.25f) * ring_pitch;
    const float w_local = fmaxf(w_m * (0.45f + 0.35f * rnd.z), 2e-6f);
    const float w_eff = fmaxf(w_local, 0.5f * px);
    const float prof = angelo_ss(w_eff, 0.0f, fabsf(d_signed));
    const float subpx = angelo_ss(ring_pitch * 0.45f, ring_pitch * 2.2f, px);
    const float cov = mix(prof * ring_keep, clamp(0.50f + 0.45f * dens, 0.0f, 0.98f), subpx) * pole_keep;

    float3 s3 = make_float3(-sinf(phi), cosf(phi), 0.0f);
    s3 = s3 - n * dot(s3, n);
    const float sl2 = dot(s3, s3);
    s3 = (sl2 > 1e-8f) ? (s3 / sqrtf(sl2)) : t0;

    hit.total_cov = cov;
    hit.cov_sum = cov;
    const float phi_s = atan2f(dot(s3, b0), dot(s3, t0));
    hit.coh_sum = make_float2(cosf(2.0f * phi_s), sinf(2.0f * phi_s)) * cov;
    hit.best_score = (cov > 1e-4f) ? 1.0f : -1.0f;
    hit.win_dir = s3;
    hit.win_rough = clamp(r_in * (0.85f + 0.30f * rnd.z), 0.01f, 1.0f);
    hit.win_depth = (cov > 1e-4f) ? (0.2f + 0.8f * rnd.x) : 0.0f;
    hit.win_slope = clamp(d_signed / fmaxf(w_eff, 1e-6f), -1.0f, 1.0f) * prof * (1.0f - subpx);
  }
  else if (has_ref) {
    angelo_scratch_eval_sheet(make_float2(sp.x, sp.y),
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
                              dir_rad,
                              spr,
                              curv,
                              r_in,
                              px,
                              seed_i,
                              0,
                              &hit);
  }
  else {
    const float3 an = angelo_abs3(n);
    float3 pw = an * an * an * an;
    const float psum = fmaxf(pw.x + pw.y + pw.z, 1e-6f);
    pw /= psum;

    angelo_scratch_eval_sheet(make_float2(sp.x, sp.y),
                              make_float3(1.0f, 0.0f, 0.0f),
                              make_float3(0.0f, 1.0f, 0.0f),
                              n,
                              t0,
                              b0,
                              pw.z,
                              pat,
                              dens,
                              w_m,
                              l_m,
                              dir_rad,
                              spr,
                              curv,
                              r_in,
                              px,
                              seed_i,
                              0,
                              &hit);
    angelo_scratch_eval_sheet(make_float2(sp.x, sp.z),
                              make_float3(1.0f, 0.0f, 0.0f),
                              make_float3(0.0f, 0.0f, 1.0f),
                              n,
                              t0,
                              b0,
                              pw.y,
                              pat,
                              dens,
                              w_m,
                              l_m,
                              dir_rad,
                              spr,
                              curv,
                              r_in,
                              px,
                              seed_i,
                              1,
                              &hit);
    angelo_scratch_eval_sheet(make_float2(sp.y, sp.z),
                              make_float3(0.0f, 1.0f, 0.0f),
                              make_float3(0.0f, 0.0f, 1.0f),
                              n,
                              t0,
                              b0,
                              pw.x,
                              pat,
                              dens,
                              w_m,
                              l_m,
                              dir_rad,
                              spr,
                              curv,
                              r_in,
                              px,
                              seed_i,
                              2,
                              &hit);
  }

  const float mask = clamp(hit.total_cov, 0.0f, 1.0f);
  const float coh = (hit.cov_sum > 1e-5f) ? clamp(len(hit.coh_sum) / hit.cov_sum, 0.0f, 1.0f) : 1.0f;
  const float3 s_dir = normalize(hit.win_dir - n * dot(hit.win_dir, n));
  float3 h_tan = cross(n, s_dir);
  const float hl2 = dot(h_tan, h_tan);
  h_tan = (hl2 > 1e-8f) ? (h_tan / sqrtf(hl2)) : b0;

  if (stack_valid(node.mask_offset)) {
    stack_store_float(stack, node.mask_offset, mask);
  }
  if (stack_valid(node.anisotropic_offset)) {
    const float aniso_out = clamp(aniso_in * mask * mix(0.35f, 1.0f, coh) * pole_keep, 0.0f, 1.0f);
    stack_store_float(stack, node.anisotropic_offset, aniso_out);
  }
  if (stack_valid(node.tangent_offset)) {
    stack_store_float3(stack, node.tangent_offset, h_tan);
  }
  if (stack_valid(node.rotation_offset)) {
    const float rot_rad = atan2f(dot(h_tan, b0), dot(h_tan, t0));
    const float rot_turn = angelo_fract(rot_rad / 6.28318530718f);
    stack_store_float(stack, node.rotation_offset, rot_turn);
  }
  if (stack_valid(node.roughness_offset)) {
    stack_store_float(stack, node.roughness_offset, (hit.best_score > -0.5f) ? hit.win_rough : r_in);
  }
  if (stack_valid(node.depth_order_offset)) {
    stack_store_float(stack, node.depth_order_offset, (hit.best_score > -0.5f) ? hit.win_depth : 0.0f);
  }
  if (stack_valid(node.normal_offset)) {
    const float3 n_out = (rel_in > 1e-6f) ? normalize(n + h_tan * (hit.win_slope * rel_in * 0.45f)) : n;
    stack_store_float3(stack, node.normal_offset, n_out);
  }
  if (stack_valid(node.scratch_dir_offset)) {
    stack_store_float3(stack, node.scratch_dir_offset, s_dir);
  }
}

CCL_NAMESPACE_END
