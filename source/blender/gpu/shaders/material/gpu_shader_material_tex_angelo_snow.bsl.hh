/* SPDX-FileCopyrightText: 2026 Andreas Xirtus (xirtus/Matsynth)
 * SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: MPL-2.0 */

/* Infinite-resolution procedural snow & glacial ice + rest-space multi-facet chromatic optical glints
 * ported from Matsynth snow.wgsl (commit 8b407c5, MPL-2.0) for Blender 5.3 EEVEE Next BSL. */

#pragma once

#include "gpu_shader_material_tex_angelo_tools.bsl.hh"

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

AngeloSnowOptics angelo_snow_optics(float rho, float grain)
{
  float3 swallows = float3(0.158f, 0.0472f, 0.0043f);
  float full = clamp(rho / 917.0f, 0.01f, 1.0f);
  float icy = angelo_ss(780.0f, 880.0f, rho);
  float r = max(grain, 2e-5f);
  float grainy = 1.5f * full / r;
  float bubbly = 1.5f * max(1.0f - full, 2e-4f) / r;
  float turns = 0.14f * exp(log(grainy) * (1.0f - icy) + log(bubbly) * icy);
  float3 eats = swallows * full * mix(1.6f, 1.0f, icy);
  AngeloSnowOptics o;
  o.deep = float3(exp(-4.0f * sqrt(eats.x / (3.0f * turns))),
                  exp(-4.0f * sqrt(eats.y / (3.0f * turns))),
                  exp(-4.0f * sqrt(eats.z / (3.0f * turns))));
  o.turns = turns;
  o.reach = float3(1.0f / sqrt(3.0f * eats.x * (eats.x + turns)),
                   1.0f / sqrt(3.0f * eats.y * (eats.y + turns)),
                   1.0f / sqrt(3.0f * eats.z * (eats.z + turns)));
  return o;
}

float2 angelo_snow_lumps(float3 p, float px)
{
  float h = 0.0f;
  float shade = 1.0f;
  float sizes[3] = {0.045f, 0.017f, 0.006f};
  for (int k = 0; k < 3; k++) {
    float size = sizes[k];
    float w = angelo_keep(size, px);
    if (w <= 0.0f) {
      break;
    }
    float o = float(k);
    float bend = 0.22f * angelo_noise(p * (2.3f / size) + float3(o * 7.0f, 3.0f, 1.0f));
    float4 g = angelo_grains(p * (1.0f / size) +
                             float3(o * 5.3f + bend, o * 2.9f - bend, o * 7.1f + bend));
    float dome = angelo_ss(0.0f, 0.62f, g.x);
    h += w * size * 0.55f * (dome * (0.30f + 0.70f * g.y) - 0.32f);
    shade *= mix(1.0f, mix(0.95f, 1.055f, angelo_ss(0.0f, 0.35f, g.x)), w);
  }
  return float2(h, shade);
}

float angelo_snow_n(float3 p, float w, float px)
{
  return angelo_noise(p * (1.0f / w)) * angelo_keep(w, px);
}

float angelo_snow_sheet(float3 q, float w, float px)
{
  return angelo_ss(w, 0.3f * w, abs(angelo_noise(q))) * angelo_keep(0.012f, px);
}

AngeloSolidRaw angelo_snow_raw(AngeloSnowAt a, float3 p)
{
  float icy = angelo_ss(780.0f, 880.0f, a.rho);
  float snow = 1.0f - icy;
  float fresh = angelo_ss(260.0f, 80.0f, a.rho) * (1.0f - a.wet);
  float up = angelo_ss(0.2f, 0.6f, a.n.y);
  float sn = sin(a.turn);
  float cs = cos(a.turn);
  float along = p.x * sn + p.z * cs;
  float across = p.x * cs - p.z * sn;

  float h = fresh * (0.0016f * angelo_snow_n(p, 0.019f, a.px) +
                     0.0010f * angelo_snow_n(p, 0.0062f, a.px) +
                     0.0006f * angelo_snow_n(p, 0.0021f, a.px));
  float bead = 7.0f * a.grain;
  float kb = angelo_keep(bead, a.px) * snow;
  if (kb > 0.0f) {
    float4 g = angelo_grains(p * (1.0f / bead));
    h += kb * bead * 0.45f * (angelo_ss(0.0f, 0.5f, g.x) * (0.4f + g.y) - 0.4f);
  }
  h += snow * (1.0f - fresh) * (0.0010f * angelo_snow_n(p, 0.060f, a.px) +
                                0.0004f * angelo_snow_n(p, 0.011f, a.px));

  float wind = a.wind * snow * up * (1.0f - a.groomed);
  if (wind > 0.0f) {
    float3 q = float3(across / 0.21f, p.y / 0.30f, along / 0.11f);
    float w = angelo_noise(q + float3(0.0f, 0.0f, 0.7f * angelo_noise(float3(across / 0.35f, 4.0f, along / 0.5f))));
    h += wind * angelo_keep(0.10f, a.px) * (0.0075f * angelo_ss(-0.10f, 0.12f, w) + 0.0045f * w) +
         wind * 0.0012f * angelo_noise(float3(across / 0.012f, 9.0f, along / 0.10f)) *
             angelo_keep(0.012f, a.px);
  }
  float combed = a.groomed * snow * up;
  if (combed > 0.0f) {
    float x = across + 0.0016f * angelo_noise(float3(across / 0.05f, 2.0f, along / 0.22f));
    float u = x / 0.0254f;
    float rib = cos(6.28318530718f * fract(u));
    float whole = angelo_ss(-0.75f, -0.25f,
                            angelo_noise(float3(across / 0.09f, 6.0f, along / 0.06f)) +
                                0.5f * angelo_noise(float3(across / 0.02f, 8.0f, along / 0.03f)));
    h += combed * angelo_keep(0.0254f, a.px) * whole * 0.0048f * pow(max(0.5f + 0.5f * rib, 1e-6f), 0.7f);
  }
  float shade = 1.0f;
  float broken = a.broken * snow;
  if (broken > 0.0f) {
    float2 l = angelo_snow_lumps(p, a.px);
    float on = angelo_ss(1.02f, 0.72f, 1.35f * (1.0f - broken) + 0.30f * angelo_fbm(p * 7.0f));
    h = mix(h, h * 0.3f + l.x + 0.010f * broken, on);
    shade = mix(shade, l.y, on);
  }

  float rho = a.rho;
  float veil = 0.0f;
  if (icy > 0.0f) {
    float cloud = angelo_fbm(p * 3.1f + float3(0.0f, 5.0f, 0.0f));
    rho = min(a.rho - 14.0f * icy * angelo_ss(0.05f, 0.9f, cloud), 917.0f);
    float bend = 0.25f * angelo_noise(p * 6.0f);
    veil = icy *
           max(angelo_snow_sheet(float3(p.x * 2.1f + bend, p.y * 0.9f, p.z * 2.1f), 0.020f, a.px),
               0.7f * angelo_snow_sheet(float3(p.x * 1.1f, p.y * 3.7f + bend, p.z * 4.3f + 7.0f), 0.014f, a.px)) *
           angelo_ss(-0.2f, 0.4f, angelo_noise(p * 1.7f));
    h += icy * (0.0040f * angelo_snow_n(p, 0.21f, a.px) + 0.0009f * angelo_snow_n(p, 0.034f, a.px)) -
         0.0004f * veil;
  }
  AngeloSnowOptics o = angelo_snow_optics(rho, a.grain * (1.0f + 3.0f * a.wet * snow));
  float tau = 0.75f * o.turns * max(a.thick + h, 0.0f);
  float through = 1.0f / (1.0f + tau);
  float3 back = o.deep * (1.0f - through);
  float3 denom = max(float3(1.0f) - back * a.under, float3(1e-4f));
  float3 c = back + through * o.deep * through * a.under / denom;
  c = mix(c, float3(0.80f, 0.86f, 0.90f), 0.65f * veil);
  c *= shade;
  float dull = mix(0.95f, 0.80f, angelo_ss(250.0f, 550.0f, a.rho));
  float frost = mix(0.10f, 0.34f,
                    angelo_ss(-0.2f, 0.7f, angelo_noise(p * 9.0f) + 0.5f * angelo_noise(p * 31.0f)));
  float r = mix(mix(dull, 0.38f, a.wet), mix(frost, 0.035f, a.wet), icy);

  AngeloSolidRaw res;
  res.c = c;
  res.r = mix(r, 0.5f, 0.6f * veil);
  res.h = h;
  return res;
}

/* Distance-adaptive rest-space snow crystal facet synthesis (EEVEE Next = Cycles parity). */
void angelo_snow_glint_facet(float3 p_yup,
                             float3 n_yup,
                             float px,
                             float share,
                             float glint_scale,
                             float3 &out_glint_n_yup,
                             float &out_glint_mask,
                             float3 &out_glint_col,
                             float &out_glint_rough)
{
  float base_cell = max(0.0015f / max(glint_scale, 0.05f), 0.0003f);
  float log_oct = max(log2(max(px / base_cell, 1.0f)), 0.0f);
  float oct_f = floor(log_oct);
  float oct_t = fract(log_oct);
  float cell = base_cell * exp2(oct_f);
  float3 q = p_yup * (1.0f / cell);
  int3 ic = int3(floor(q));
  uint id = angelo_hash(ic.x, ic.y, ic.z);
  float3 r = angelo_three(id);
  float3 t = angelo_three((id * 0x9e3779b1u) ^ (id >> 13u));

  /* Random crystal micro-facet tilted around surface normal (upper hemisphere). */
  float cos_th = mix(0.68f, 1.0f, r.x);
  float sin_th = sqrt(max(1.0f - cos_th * cos_th, 0.0f));
  float phi = 6.2831853f * r.y;
  float3 up_ref = (abs(n_yup.x) < 0.8f) ? float3(1.0f, 0.0f, 0.0f) : float3(0.0f, 1.0f, 0.0f);
  float3 tu = normalize(up_ref - n_yup * dot(up_ref, n_yup));
  float3 tv = cross(n_yup, tu);
  float3 facet_n = normalize(n_yup * cos_th + (tu * cos(phi) + tv * sin(phi)) * sin_th);

  float near_cell = angelo_ss(0.46f, 0.14f, length(fract(q) - float3(0.3f) - 0.4f * t));
  float active_cell = angelo_ss(0.35f, 0.92f, r.z);
  float far_fade = clamp(oct_f * 0.22f + oct_t * 0.12f, 0.0f, 1.0f);

  /* Subtle prismatic ice-crystal dispersion tint (fades to neutral white at distance). */
  float3 prism = mix(float3(1.0f),
                     float3(0.84f + 0.30f * t.x, 0.90f + 0.18f * t.y, 0.96f + 0.14f * t.z),
                     0.65f * (1.0f - far_fade));

  out_glint_n_yup = normalize(mix(facet_n, n_yup, 0.72f * far_fade));
  out_glint_mask = clamp(share * mix(near_cell * active_cell, 0.18f, far_fade), 0.0f, 1.0f);
  out_glint_col = clamp(prism, float3(0.75f), float3(1.2f));
  out_glint_rough = mix(0.045f, 0.24f, far_fade);
}

[[node]]
void node_tex_angelo_snow(float3 coordinates,
                          float3 normal_in,
                          float4 under_color,
                          float scale,
                          float density,
                          float grain_size,
                          float broken,
                          float groomed,
                          float wind,
                          float wind_angle,
                          float wetness,
                          float thickness,
                          float glint_scale,
                          float min_footprint,
                          float preset,
                          [[resource_table]] KernelGlobals &kg,
                          const ShadingData &sd,
                          float4 &out_color,
                          float3 &out_normal,
                          float &out_roughness,
                          float &out_height,
                          float3 &out_reach,
                          float3 &out_glint_normal,
                          float &out_glint_mask,
                          float4 &out_glint_color,
                          float &out_glint_roughness)
{
  float sc = max(abs(scale), 1e-4f);
  float3 sp = coordinates * sc;
  float px = angelo_px_footprint(sp, max(min_footprint, 0.0001f), kg);
  float3 n_z = (dot(normal_in, normal_in) > 1e-8f) ? normalize(normal_in) : normalize(sd.N);

  /* Optional preset overrides when preset > 0 (0 = CUSTOM uses socket values directly). */
  int pr = int(preset + 0.5f);
  float rho = clamp(density, 40.0f, 917.0f);
  float gr = max(grain_size, 2e-5f);
  float brk = clamp(broken, 0.0f, 1.0f);
  float grm = clamp(groomed, 0.0f, 1.0f);
  float wnd = clamp(wind, 0.0f, 1.0f);
  float wet = clamp(wetness, 0.0f, 1.0f);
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
  a.px = px;
  a.under = under_color.xyz;
  a.grain = gr;
  a.broken = brk;
  a.groomed = grm;
  a.wind = wnd;
  a.turn = wind_angle;
  a.wet = wet;
  a.thick = max(thickness, 0.0f);

  AngeloSolidRaw w = angelo_snow_raw(a, a.p);
  float e = max(a.px, 0.00025f);
  float3 t = (abs(a.n.x) < 0.8f) ? float3(1.0f, 0.0f, 0.0f) : float3(0.0f, 1.0f, 0.0f);
  float3 u = normalize(t - a.n * dot(t, a.n));
  float3 v = cross(a.n, u);
  float hu = (angelo_snow_raw(a, a.p + u * e).h - w.h) / e;
  float hv = (angelo_snow_raw(a, a.p + v * e).h - w.h) / e;
  float3 n_yup = normalize(a.n - u * hu - v * hv);

  float share = mix(0.12f, 1.0f, angelo_ss(300.0f, 70.0f, a.rho)) *
                (1.0f - 0.8f * a.wet) * (1.0f - angelo_ss(780.0f, 880.0f, a.rho));
  float3 gn_yup = n_yup;
  float gmask = 0.0f;
  float3 gcol = float3(1.0f);
  float grough = 0.08f;
  angelo_snow_glint_facet(a.p, n_yup, a.px, share, glint_scale, gn_yup, gmask, gcol, grough);

  out_color = float4(clamp(w.c, float3(0.003f), float3(0.985f)), 1.0f);
  out_normal = normalize(angelo_to_zup(n_yup));
  out_roughness = clamp(w.r, 0.03f, 1.0f);
  out_height = w.h;
  out_reach = angelo_snow_optics(a.rho, a.grain).reach;
  out_glint_normal = normalize(angelo_to_zup(gn_yup));
  out_glint_mask = gmask;
  out_glint_color = float4(gcol, 1.0f);
  out_glint_roughness = grough;
}
