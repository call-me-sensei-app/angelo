/* SPDX-FileCopyrightText: 2026 Andreas Xirtus (xirtus/Matsynth)
 * SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: MPL-2.0 */

/* Infinite-resolution procedural snow & glacial ice + rest-space multi-facet chromatic optical glints
 * ported from Matsynth snow.wgsl (commit 8b407c5, MPL-2.0) for Cycles SVM (CPU/Metal/CUDA/HIP/oneAPI). */

#pragma once

#include "kernel/svm/angelo_tools.h"

CCL_NAMESPACE_BEGIN

struct AngeloSnowAt {
  float3 p;
  float rho;
  float3 n;
  float px;
  float3 under;
  float grain;
  float broken;
  float groomed;
  float wind;
  float turn;
  float wet;
  float thick;
};

struct AngeloSnowOptics {
  float3 deep;
  float turns;
  float3 reach;
};

ccl_device AngeloSnowOptics angelo_snow_optics(const float rho, const float grain)
{
  const float3 swallows = make_float3(0.158f, 0.0472f, 0.0043f);
  const float full = clamp(rho / 917.0f, 0.01f, 1.0f);
  const float icy = angelo_ss(780.0f, 880.0f, rho);
  const float r = fmaxf(grain, 2e-5f);
  const float grainy = 1.5f * full / r;
  const float bubbly = 1.5f * fmaxf(1.0f - full, 2e-4f) / r;
  const float turns = 0.14f * expf(logf(grainy) * (1.0f - icy) + logf(bubbly) * icy);
  const float3 eats = swallows * full * mix(1.6f, 1.0f, icy);
  AngeloSnowOptics o;
  o.deep = make_float3(expf(-4.0f * sqrtf(eats.x / (3.0f * turns))),
                       expf(-4.0f * sqrtf(eats.y / (3.0f * turns))),
                       expf(-4.0f * sqrtf(eats.z / (3.0f * turns))));
  o.turns = turns;
  o.reach = make_float3(1.0f / sqrtf(3.0f * eats.x * (eats.x + turns)),
                        1.0f / sqrtf(3.0f * eats.y * (eats.y + turns)),
                        1.0f / sqrtf(3.0f * eats.z * (eats.z + turns)));
  return o;
}

ccl_device float2 angelo_snow_lumps(const float3 p, const float px)
{
  float h = 0.0f;
  float shade = 1.0f;
  const float sizes[3] = {0.045f, 0.017f, 0.006f};
  for (int k = 0; k < 3; k++) {
    const float size = sizes[k];
    const float w = angelo_keep(size, px);
    if (w <= 0.0f) { break; }
    const float o = float(k);
    const float bend = 0.22f * angelo_noise(p * (2.3f / size) + make_float3(o * 7.0f, 3.0f, 1.0f));
    const float4 g = angelo_grains(p * (1.0f / size) +
                                   make_float3(o * 5.3f + bend, o * 2.9f - bend, o * 7.1f + bend));
    const float dome = angelo_ss(0.0f, 0.62f, g.x);
    h += w * size * 0.55f * (dome * (0.30f + 0.70f * g.y) - 0.32f);
    shade *= mix(1.0f, mix(0.95f, 1.055f, angelo_ss(0.0f, 0.35f, g.x)), w);
  }
  return make_float2(h, shade);
}

ccl_device_inline float angelo_snow_n(const float3 p, const float w, const float px)
{
  return angelo_noise(p * (1.0f / w)) * angelo_keep(w, px);
}

ccl_device_inline float angelo_snow_sheet(const float3 q, const float w, const float px)
{
  return angelo_ss(w, 0.3f * w, fabsf(angelo_noise(q))) * angelo_keep(0.012f, px);
}

ccl_device AngeloSolidRaw angelo_snow_raw(const AngeloSnowAt a, const float3 p)
{
  const float icy = angelo_ss(780.0f, 880.0f, a.rho);
  const float snow = 1.0f - icy;
  const float fresh = angelo_ss(260.0f, 80.0f, a.rho) * (1.0f - a.wet);
  const float up = angelo_ss(0.2f, 0.6f, a.n.y);
  const float sn = sinf(a.turn);
  const float cs = cosf(a.turn);
  const float along = p.x * sn + p.z * cs;
  const float across = p.x * cs - p.z * sn;

  float h = fresh * (0.0016f * angelo_snow_n(p, 0.019f, a.px) +
                     0.0010f * angelo_snow_n(p, 0.0062f, a.px) +
                     0.0006f * angelo_snow_n(p, 0.0021f, a.px));
  const float bead = 7.0f * a.grain;
  const float kb = angelo_keep(bead, a.px) * snow;
  if (kb > 0.0f) {
    const float4 g = angelo_grains(p * (1.0f / bead));
    h += kb * bead * 0.45f * (angelo_ss(0.0f, 0.5f, g.x) * (0.4f + g.y) - 0.4f);
  }
  h += snow * (1.0f - fresh) * (0.0010f * angelo_snow_n(p, 0.060f, a.px) +
                                0.0004f * angelo_snow_n(p, 0.011f, a.px));

  const float wind = a.wind * snow * up * (1.0f - a.groomed);
  if (wind > 0.0f) {
    const float3 q = make_float3(across / 0.21f, p.y / 0.30f, along / 0.11f);
    const float w = angelo_noise(q + make_float3(0.0f, 0.0f, 0.7f * angelo_noise(make_float3(across / 0.35f, 4.0f, along / 0.5f))));
    h += wind * angelo_keep(0.10f, a.px) * (0.0075f * angelo_ss(-0.10f, 0.12f, w) + 0.0045f * w) +
         wind * 0.0012f * angelo_noise(make_float3(across / 0.012f, 9.0f, along / 0.10f)) * angelo_keep(0.012f, a.px);
  }
  const float combed = a.groomed * snow * up;
  if (combed > 0.0f) {
    const float x = across + 0.0016f * angelo_noise(make_float3(across / 0.05f, 2.0f, along / 0.22f));
    const float rib = cosf(6.28318530718f * angelo_fract(x / 0.0254f));
    const float whole = angelo_ss(-0.75f, -0.25f,
                                  angelo_noise(make_float3(across / 0.09f, 6.0f, along / 0.06f)) +
                                      0.5f * angelo_noise(make_float3(across / 0.02f, 8.0f, along / 0.03f)));
    h += combed * angelo_keep(0.0254f, a.px) * whole * 0.0048f * powf(fmaxf(0.5f + 0.5f * rib, 1e-6f), 0.7f);
  }
  float shade = 1.0f;
  const float broken = a.broken * snow;
  if (broken > 0.0f) {
    const float2 l = angelo_snow_lumps(p, a.px);
    const float on = angelo_ss(1.02f, 0.72f, 1.35f * (1.0f - broken) + 0.30f * angelo_fbm(p * 7.0f));
    h = mix(h, h * 0.3f + l.x + 0.010f * broken, on);
    shade = mix(shade, l.y, on);
  }

  float rho = a.rho;
  float veil = 0.0f;
  if (icy > 0.0f) {
    const float cloud = angelo_fbm(p * 3.1f + make_float3(0.0f, 5.0f, 0.0f));
    rho = fminf(a.rho - 14.0f * icy * angelo_ss(0.05f, 0.9f, cloud), 917.0f);
    const float bend = 0.25f * angelo_noise(p * 6.0f);
    veil = icy *
           fmaxf(angelo_snow_sheet(make_float3(p.x * 2.1f + bend, p.y * 0.9f, p.z * 2.1f), 0.020f, a.px),
                 0.7f * angelo_snow_sheet(make_float3(p.x * 1.1f, p.y * 3.7f + bend, p.z * 4.3f + 7.0f), 0.014f, a.px)) *
           angelo_ss(-0.2f, 0.4f, angelo_noise(p * 1.7f));
    h += icy * (0.0040f * angelo_snow_n(p, 0.21f, a.px) + 0.0009f * angelo_snow_n(p, 0.034f, a.px)) - 0.0004f * veil;
  }
  const AngeloSnowOptics o = angelo_snow_optics(rho, a.grain * (1.0f + 3.0f * a.wet * snow));
  const float tau = 0.75f * o.turns * fmaxf(a.thick + h, 0.0f);
  const float through = 1.0f / (1.0f + tau);
  const float3 back = o.deep * (1.0f - through);
  const float3 denom = angelo_max3(make_float3(1.0f, 1.0f, 1.0f) - back * a.under, make_float3(1e-4f, 1e-4f, 1e-4f));
  float3 c = back + (through * through * o.deep * a.under) / denom;
  c = mix(c, make_float3(0.80f, 0.86f, 0.90f), 0.65f * veil) * shade;
  const float dull = mix(0.95f, 0.80f, angelo_ss(250.0f, 550.0f, a.rho));
  const float frost = mix(0.10f, 0.34f, angelo_ss(-0.2f, 0.7f, angelo_noise(p * 9.0f) + 0.5f * angelo_noise(p * 31.0f)));
  const float r = mix(mix(dull, 0.38f, a.wet), mix(frost, 0.035f, a.wet), icy);

  AngeloSolidRaw out;
  out.c = c; out.r = mix(r, 0.5f, 0.6f * veil); out.h = h;
  return out;
}

ccl_device_noinline void svm_node_tex_angelo_snow(const ccl_private ShaderData *sd,
                                                  const uint32_t path_flag,
                                                  ccl_private float *ccl_restrict stack,
                                                  const ccl_global SVMNodeTexAngeloSnow &ccl_restrict node)
{
  const float3 co = stack_load_float3(stack, node.coordinates);
  const float3 n_in = stack_load(stack, node.normal);
  const float3 under_c = stack_load(stack, node.under_color);
  const float sc = fmaxf(fabsf(stack_load(stack, node.scale)), 1e-4f);
  const float min_fp = fmaxf(stack_load(stack, node.min_footprint), 0.0001f);
  const float3 sp = co * sc;
  const float3 n_z = (dot(n_in, n_in) > 1e-8f) ? normalize(n_in) : sd->N;

  float rho = clamp(stack_load(stack, node.density), 40.0f, 917.0f);
  float gr = fmaxf(stack_load(stack, node.grain_size), 2e-5f);
  float brk = clamp(stack_load(stack, node.broken), 0.0f, 1.0f);
  float grm = clamp(stack_load(stack, node.groomed), 0.0f, 1.0f);
  float wnd = clamp(stack_load(stack, node.wind), 0.0f, 1.0f);
  float wet = clamp(stack_load(stack, node.wetness), 0.0f, 1.0f);
  const int pr = node.snow_preset;
  if (pr == 1) { rho = 110.0f; gr = 0.00018f; brk = 0.0f; grm = 0.0f; wnd = 0.15f; wet = 0.0f; }
  else if (pr == 2) { rho = 340.0f; gr = 0.00032f; brk = 0.0f; grm = 0.0f; wnd = 0.25f; wet = 0.0f; }
  else if (pr == 3) { rho = 310.0f; gr = 0.00028f; brk = 0.0f; grm = 0.0f; wnd = 0.90f; wet = 0.0f; }
  else if (pr == 4) { rho = 420.0f; gr = 0.00035f; brk = 0.0f; grm = 0.95f; wnd = 0.0f; wet = 0.0f; }
  else if (pr == 5) { rho = 320.0f; gr = 0.00040f; brk = 0.85f; grm = 0.0f; wnd = 0.15f; wet = 0.05f; }
  else if (pr == 6) { rho = 520.0f; gr = 0.00065f; brk = 0.35f; grm = 0.0f; wnd = 0.0f; wet = 0.85f; }
  else if (pr == 7) { rho = 900.0f; gr = 0.00080f; brk = 0.0f; grm = 0.0f; wnd = 0.0f; wet = 0.20f; }

  AngeloSnowAt a;
  a.p = angelo_to_yup(sp);
  a.rho = rho;
  a.n = normalize(angelo_to_yup(n_z));
  a.px = angelo_svm_px(sd, path_flag, sc, min_fp);
  a.under = under_c;
  a.grain = gr;
  a.broken = brk;
  a.groomed = grm;
  a.wind = wnd;
  a.turn = stack_load(stack, node.wind_angle);
  a.wet = wet;
  a.thick = fmaxf(stack_load(stack, node.thickness), 0.0f);

  const AngeloSolidRaw w = angelo_snow_raw(a, a.p);
  float3 n_yup = a.n;
  const bool need_n = stack_valid(node.normal_offset) || stack_valid(node.glint_normal_offset);
  if (need_n) {
    const float e = fmaxf(a.px, 0.00025f);
    const float3 t = (fabsf(a.n.x) < 0.8f) ? make_float3(1.0f, 0.0f, 0.0f) : make_float3(0.0f, 1.0f, 0.0f);
    const float3 u = normalize(t - a.n * dot(t, a.n));
    const float3 v = cross(a.n, u);
    const float hu = (angelo_snow_raw(a, a.p + u * e).h - w.h) / e;
    const float hv = (angelo_snow_raw(a, a.p + v * e).h - w.h) / e;
    n_yup = normalize(a.n - u * hu - v * hv);
  }

  if (stack_valid(node.color_offset)) {
    stack_store_float3(stack, node.color_offset, clamp(w.c, make_float3(0.003f, 0.003f, 0.003f), make_float3(0.985f, 0.985f, 0.985f)));
  }
  if (stack_valid(node.normal_offset)) {
    stack_store_float3(stack, node.normal_offset, normalize(angelo_to_zup(n_yup)));
  }
  if (stack_valid(node.roughness_offset)) {
    stack_store_float(stack, node.roughness_offset, clamp(w.r, 0.03f, 1.0f));
  }
  if (stack_valid(node.height_offset)) {
    stack_store_float(stack, node.height_offset, w.h);
  }
  if (stack_valid(node.reach_offset)) {
    stack_store_float3(stack, node.reach_offset, angelo_snow_optics(a.rho, a.grain).reach);
  }

  const bool need_glint = stack_valid(node.glint_normal_offset) || stack_valid(node.glint_mask_offset) ||
                          stack_valid(node.glint_color_offset) || stack_valid(node.glint_roughness_offset);
  if (need_glint) {
    const float gscale = fmaxf(stack_load(stack, node.glint_scale), 0.05f);
    const float share = mix(0.12f, 1.0f, angelo_ss(300.0f, 70.0f, a.rho)) *
                        (1.0f - 0.8f * a.wet) * (1.0f - angelo_ss(780.0f, 880.0f, a.rho));
    const float base_cell = fmaxf(0.0015f / gscale, 0.0003f);
    const float log_oct = fmaxf(logf(fmaxf(a.px / base_cell, 1.0f)) * 1.44269504f, 0.0f);
    const float oct_f = floorf(log_oct);
    const float oct_t = log_oct - oct_f;
    const float cell = base_cell * expf(oct_f * 0.69314718f);
    const float3 q = a.p * (1.0f / cell);
    const float3 fq = angelo_floor3(q);
    const uint id = angelo_hash(int(fq.x), int(fq.y), int(fq.z));
    const float3 r = angelo_three(id);
    const float3 t = angelo_three((id * 0x9e3779b1u) ^ (id >> 13u));

    const float cos_th = mix(0.68f, 1.0f, r.x);
    const float sin_th = sqrtf(fmaxf(1.0f - cos_th * cos_th, 0.0f));
    const float phi = 6.2831853f * r.y;
    const float3 up_ref = (fabsf(n_yup.x) < 0.8f) ? make_float3(1.0f, 0.0f, 0.0f) : make_float3(0.0f, 1.0f, 0.0f);
    const float3 tu = normalize(up_ref - n_yup * dot(up_ref, n_yup));
    const float3 tv = cross(n_yup, tu);
    const float3 facet_n = normalize(n_yup * cos_th + (tu * cosf(phi) + tv * sinf(phi)) * sin_th);

    const float near_cell = angelo_ss(0.46f, 0.14f, len(angelo_fract3(q) - make_float3(0.3f, 0.3f, 0.3f) - 0.4f * t));
    const float active_cell = angelo_ss(0.35f, 0.92f, r.z);
    const float far_fade = clamp(oct_f * 0.22f + oct_t * 0.12f, 0.0f, 1.0f);
    const float3 prism = mix(make_float3(1.0f, 1.0f, 1.0f),
                             make_float3(0.84f + 0.30f * t.x, 0.90f + 0.18f * t.y, 0.96f + 0.14f * t.z),
                             0.65f * (1.0f - far_fade));

    if (stack_valid(node.glint_normal_offset)) {
      stack_store_float3(stack, node.glint_normal_offset, normalize(angelo_to_zup(normalize(mix(facet_n, n_yup, 0.72f * far_fade)))));
    }
    if (stack_valid(node.glint_mask_offset)) {
      stack_store_float(stack, node.glint_mask_offset, clamp(share * mix(near_cell * active_cell, 0.18f, far_fade), 0.0f, 1.0f));
    }
    if (stack_valid(node.glint_color_offset)) {
      stack_store_float3(stack, node.glint_color_offset, clamp(prism, make_float3(0.75f, 0.75f, 0.75f), make_float3(1.2f, 1.2f, 1.2f)));
    }
    if (stack_valid(node.glint_roughness_offset)) {
      stack_store_float(stack, node.glint_roughness_offset, mix(0.045f, 0.24f, far_fade));
    }
  }
}

CCL_NAMESPACE_END
