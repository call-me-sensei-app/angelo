/* SPDX-FileCopyrightText: 2026 Andreas Xirtus (xirtus/Matsynth)
 * SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: MPL-2.0 */

/* Infinite-resolution procedural soil & earth shader ported from Matsynth earth.wgsl
 * (commit 8b407c5, MPL-2.0) for Blender 5.3 EEVEE Next BSL. Zero texture bindings. */

#pragma once

#include "gpu_shader_material_tex_angelo_tools.bsl.hh"

struct AngeloEarthAt {
  float3 p;
  float deep;
  float3 n;
  float px;
  uint earth;
  float loose;
  float sat;
  float film;
  float wear;
  float cover;
};

struct AngeloEarthProfile {
  float3 a;
  float3 b;
  float3 c;
  float3 d;
  float3 ends;
  float crumb;
  float3 stone;
  float stones;
  float3 shade;
  float crack;
  float3 lit;
};

AngeloEarthProfile angelo_earth_profile(uint e)
{
  float3 grass0 = float3(0.026f, 0.044f, 0.012f);
  float3 grass1 = float3(0.105f, 0.150f, 0.042f);
  float3 turf0 = float3(0.040f, 0.050f, 0.018f);
  float3 turf1 = float3(0.160f, 0.165f, 0.065f);
  AngeloEarthProfile pr;
  if (e == 0u) {
    pr.a = float3(0.034f, 0.022f, 0.014f);
    pr.b = float3(0.064f, 0.040f, 0.024f);
    pr.c = float3(0.165f, 0.098f, 0.050f);
    pr.d = float3(0.26f, 0.185f, 0.115f);
    pr.ends = float3(0.03f, 0.12f, 0.45f);
    pr.crumb = 0.0065f;
    pr.stone = float3(0.21f, 0.19f, 0.16f);
    pr.stones = 0.10f;
    pr.shade = float3(0.022f, 0.036f, 0.007f);
    pr.crack = 0.0f;
    pr.lit = float3(0.120f, 0.150f, 0.030f);
  }
  else if (e == 1u) {
    pr.a = float3(0.080f, 0.056f, 0.035f);
    pr.b = float3(0.084f, 0.058f, 0.038f);
    pr.c = float3(0.185f, 0.125f, 0.075f);
    pr.d = float3(0.29f, 0.22f, 0.145f);
    pr.ends = float3(0.02f, 0.22f, 0.60f);
    pr.crumb = 0.0060f;
    pr.stone = float3(0.25f, 0.22f, 0.18f);
    pr.stones = 0.07f;
    pr.shade = grass0;
    pr.crack = 0.25f;
    pr.lit = grass1;
  }
  else if (e == 2u) {
    pr.a = float3(0.034f, 0.024f, 0.017f);
    pr.b = float3(0.048f, 0.033f, 0.023f);
    pr.c = float3(0.150f, 0.100f, 0.060f);
    pr.d = float3(0.27f, 0.20f, 0.13f);
    pr.ends = float3(0.05f, 0.38f, 0.70f);
    pr.crumb = 0.0070f;
    pr.stone = float3(0.24f, 0.21f, 0.18f);
    pr.stones = 0.03f;
    pr.shade = grass0;
    pr.crack = 0.0f;
    pr.lit = grass1;
  }
  else if (e == 3u) {
    pr.a = float3(0.120f, 0.072f, 0.043f);
    pr.b = float3(0.155f, 0.083f, 0.046f);
    pr.c = float3(0.30f, 0.130f, 0.060f);
    pr.d = float3(0.35f, 0.200f, 0.110f);
    pr.ends = float3(0.015f, 0.10f, 0.55f);
    pr.crumb = 0.0110f;
    pr.stone = float3(0.27f, 0.20f, 0.15f);
    pr.stones = 0.03f;
    pr.shade = turf0;
    pr.crack = 1.0f;
    pr.lit = turf1;
  }
  else if (e == 4u) {
    pr.a = float3(0.150f, 0.115f, 0.077f);
    pr.b = float3(0.185f, 0.140f, 0.092f);
    pr.c = float3(0.33f, 0.245f, 0.150f);
    pr.d = float3(0.42f, 0.33f, 0.22f);
    pr.ends = float3(0.02f, 0.16f, 0.50f);
    pr.crumb = 0.0028f;
    pr.stone = float3(0.33f, 0.28f, 0.22f);
    pr.stones = 0.05f;
    pr.shade = turf0;
    pr.crack = 0.0f;
    pr.lit = turf1;
  }
  else {
    pr.a = float3(0.078f, 0.058f, 0.040f);
    pr.b = float3(0.120f, 0.092f, 0.067f);
    pr.c = float3(0.34f, 0.290f, 0.220f);
    pr.d = float3(0.62f, 0.60f, 0.53f);
    pr.ends = float3(0.02f, 0.14f, 0.32f);
    pr.crumb = 0.0065f;
    pr.stone = float3(0.60f, 0.58f, 0.52f);
    pr.stones = 0.26f;
    pr.shade = turf0;
    pr.crack = 0.0f;
    pr.lit = turf1;
  }
  return pr;
}

float angelo_earth_thread(float3 p, float f)
{
  return length(float2(angelo_noise(p * f), angelo_noise(p * f + float3(19.7f, 7.3f, 41.1f)))) /
         (1.7f * f);
}

float3 angelo_earth_pebble(float3 p, float f, float share)
{
  float3 q = p * f;
  float3 i = floor(q);
  int3 c = int3(i);
  float3 best = float3(9.0f, 0.0f, 0.0f);
  float bump = 1.0f + 0.20f * angelo_noise(q * 3.1f) + 0.10f * angelo_noise(q * 7.7f);
  for (int k = 0; k < 27; k++) {
    int3 o = int3(k % 3, (k / 3) % 3, k / 9) - int3(1);
    uint id = angelo_hash(c.x + o.x, c.y + o.y, c.z + o.z);
    if (angelo_unit(id) > share) {
      continue;
    }
    float3 r = angelo_three((id * 0x9e3779b1u) ^ (id >> 13u));
    float3 t = angelo_three((id * 0x85ebca6bu) ^ (id >> 11u));
    float3 d = q - i - float3(o) - r;
    float sn = sin(t.x * 6.2831853f);
    float cs = cos(t.x * 6.2831853f);
    float3 e = float3(d.x * cs + d.z * sn, (d.z * cs - d.x * sn) / mix(0.58f, 0.95f, t.z), d.y / 0.62f);
    float l = length(e) / mix(0.20f, 0.52f, t.y) * bump;
    if (l < best.x) {
      best = float3(l, r.x, r.y);
    }
  }
  return best;
}

float2 angelo_earth_site(float2 i, int2 o, float2 x)
{
  float3 r = angelo_three(angelo_hash(int(i.x) + o.x, 77, int(i.y) + o.y));
  return i + float2(o) + float2(0.12f) + 0.76f * r.xy - x;
}

float angelo_earth_plates(float2 x)
{
  float2 i = floor(x);
  float2 near_pt = float2(0.0f);
  float least = 9.0f;
  for (int k = 0; k < 9; k++) {
    float2 q = angelo_earth_site(i, int2(k % 3, k / 3) - int2(1), x);
    float d2 = dot(q, q);
    if (d2 < least) {
      least = d2;
      near_pt = q;
    }
  }
  float edge = 9.0f;
  for (int k = 0; k < 25; k++) {
    float2 q = angelo_earth_site(i, int2(k % 5, k / 5) - int2(2), x);
    float2 u = q - near_pt;
    float l = length(u);
    if (l > 1e-4f) {
      edge = min(edge, dot(0.5f * (q + near_pt), u) / l);
    }
  }
  return edge;
}

float angelo_earth_dome(float4 g)
{
  return angelo_ss(0.0f, 0.5f, g.x);
}

float angelo_earth_pit(float4 g, float least, float mean, float k)
{
  return mix(mean, mix(least, 1.0f, angelo_ss(0.0f, 0.32f, g.x)), k);
}

float angelo_earth_stick(float u, float v, float z)
{
  return angelo_ss(0.42f, 0.56f, angelo_noise(float3(u * 46.0f, z, v * 460.0f)));
}

float2 angelo_earth_layer(float2 below, float3 p, float n, float f, float share, float mean, float px)
{
  float k = angelo_keep(0.8f / f, px);
  if (k <= 0.0f) {
    return below;
  }
  float3 q = angelo_earth_pebble(p + n * float3(5.3f, 2.9f, 7.1f), f, share);
  float g = q.x / 1.6f;
  float on = angelo_ss(1.0f, 0.92f, g);
  float under = 1.0f - 0.45f * angelo_ss(1.25f, 1.0f, g);
  float own = (0.78f + 0.44f * q.y) * (1.0f - 0.45f * angelo_ss(0.50f, 1.0f, g));
  float t = mix(below.x * under, own * mix(1.0f, below.x, 0.55f), on);
  float l = mix(below.y, (0.50f * sqrt(max(1.0f - g * g, 0.0f)) + 0.05f) / f + 0.45f * below.y, on);
  return mix(below, float2(t / mean, l), k);
}

float2 angelo_earth_lumps(float3 p, float size, float px)
{
  float grit = angelo_noise(p * (2.6f / size)) * angelo_keep(0.4f * size, px);
  float2 w = float2(1.0f + 0.30f * grit, 0.10f * size * grit);
  w = angelo_earth_layer(w, p, 0.0f, 1.10f / size, 1.0f, 0.8529f, px);
  w = angelo_earth_layer(w, p, 1.0f, 0.42f / size, 0.85f, 0.8674f, px);
  w = angelo_earth_layer(w, p, 2.0f, 0.20f / size, 0.45f, 0.9204f, px);
  return float2(w.x, w.y - 0.6f * size);
}

AngeloSolidRaw angelo_earth_raw(AngeloEarthAt a, float3 p)
{
  AngeloEarthProfile s = angelo_earth_profile(a.earth);
  float up = angelo_ss(0.35f, 0.75f, a.n.y);
  float heap = angelo_ss(0.4f, 7.0f, a.loose);
  float hard = a.wear * (1.0f - heap);

  float d0 = max(a.deep + a.p.y - p.y, 0.0f);
  float d = d0 * (1.0f + 0.30f * angelo_noise(p * 2.9f)) +
            0.10f * s.ends.x * angelo_noise(p * 40.0f) +
            0.02f * angelo_ss(0.02f, 0.15f, d0) * angelo_fbm(p * 11.0f);
  float3 c = mix(s.a, s.b, angelo_ss(s.ends.x * 0.5f, s.ends.x * 1.5f, d));
  c = mix(c, s.c, angelo_ss(s.ends.y * 0.82f, s.ends.y * 1.18f, d));
  c = mix(c, s.d, angelo_ss(s.ends.z * 0.84f, s.ends.z * 1.16f, d));
  c = mix(c, mix(c, s.c, 0.18f) * 1.10f, heap);
  c *= 1.0f + 0.16f * angelo_fbm(p * 4.3f);

  float3 bend = float3(angelo_noise(p * 60.0f),
                       angelo_noise(p * 60.0f + float3(31.0f, 0.0f, 0.0f)),
                       angelo_noise(p * 60.0f + float3(0.0f, 57.0f, 0.0f))) * 0.35f;
  float size = s.crumb;
  float kb = angelo_keep(3.0f * size, a.px);
  float km = angelo_keep(1.1f * size, a.px);
  float ks = angelo_keep(0.36f * size, a.px);
  float4 big = float4(0.0f);
  float4 mid = float4(0.0f);
  float4 sml = float4(0.0f);
  if (heap < 1.0f) {
    if (kb > 0.0f) { big = angelo_grains(p * (0.30f / size) + bend); }
    if (km > 0.0f) { mid = angelo_grains(p * (0.85f / size) + bend); }
    if (ks > 0.0f) { sml = angelo_grains(p * (2.7f / size)); }
  }
  float open_f = (1.0f - 0.85f * hard) *
                 (1.0f - 0.65f * s.crack * up * (1.0f - heap) * angelo_ss(0.6f, 0.2f, a.sat));
  float rough = open_f * max(mix(0.55f, 1.0f, angelo_ss(-0.4f, 0.4f, angelo_noise(p * 13.0f))), heap);
  float h = rough * size *
            (0.85f * (angelo_earth_dome(big) * (0.5f + big.y) - 0.35f) * kb +
             0.42f * (angelo_earth_dome(mid) * (0.4f + mid.y) - 0.3f) * km +
             0.13f * (angelo_earth_dome(sml) - 0.4f) * ks);
  float shade = angelo_earth_pit(big, 0.62f, 0.816f, kb) *
                angelo_earth_pit(mid, 0.58f, 0.797f, km) *
                angelo_earth_pit(sml, 0.72f, 0.865f, ks) / 0.729f;
  float tone = mix(1.0f,
                   shade * (1.0f + 0.24f * (big.z - 0.5f) * kb + 0.30f * (mid.z - 0.5f) * km),
                   0.30f + 0.70f * rough);
  if (heap > 0.0f) {
    float2 l = angelo_earth_lumps(p, size, a.px);
    tone = mix(tone, l.x, heap);
    h = mix(h, l.y, heap);
  }
  c *= tone;
  c *= 1.0f + 0.09f * hard;
  float r = mix(0.96f, 0.80f, hard);

  float dry = angelo_ss(0.45f, 0.10f, a.sat) * s.crack * up * (1.0f - heap) *
              angelo_ss(0.30f, 0.05f, a.deep) * angelo_keep(0.012f, a.px);
  if (dry > 0.0f) {
    float gap = angelo_earth_plates(
        p.xz * 11.0f + 0.10f * float2(angelo_noise(p * 38.0f),
                                      angelo_noise(p * 38.0f + float3(31.0f, 0.0f, 0.0f))));
    float line = angelo_ss(0.050f, 0.018f, gap) * dry * angelo_ss(-0.55f, 0.1f, angelo_noise(p * 3.1f));
    c *= 1.0f - 0.80f * line;
    h -= 0.007f * line;
  }

  float share = s.stones * (0.5f + 2.2f * angelo_ss(0.05f, s.ends.z, d));
  float3 g1 = float3(9.0f, 0.5f, 0.5f);
  float3 g2 = g1;
  if (angelo_keep(0.5f / 21.0f, a.px) > 0.0f) { g1 = angelo_earth_pebble(p, 21.0f, share); }
  if (angelo_keep(0.5f / 52.0f, a.px) > 0.0f) {
    g2 = angelo_earth_pebble(p + float3(3.7f, 1.9f, 8.3f), 52.0f, 1.4f * share);
  }
  bool first = g1.x < g2.x;
  float3 g = first ? g1 : g2;
  float wide = first ? (1.0f / 21.0f) : (1.0f / 52.0f);
  float kw = angelo_keep(0.5f * wide, a.px);
  float stone = angelo_ss(1.0f, 0.94f, g.x) * kw;
  float face = 1.0f + 0.10f * angelo_noise(p * 170.0f) +
               0.14f * angelo_noise(p * 700.0f) * angelo_keep(0.0014f, a.px) +
               0.45f * (g.y - 0.5f);
  float3 rock = s.stone * face * float3(1.0f + 0.16f * (g.z - 0.5f), 1.0f, 1.0f - 0.22f * (g.z - 0.5f));
  float clean = 0.90f - 0.45f * angelo_ss(0.55f, 1.0f, g.x) -
                0.35f * angelo_ss(-0.1f, 0.5f, angelo_noise(p * 75.0f));
  c = mix(c, rock, stone * clean);
  c *= 1.0f - 0.42f * angelo_ss(1.25f, 1.0f, g.x) * (1.0f - stone) * kw;
  h = mix(h, wide * 0.17f * sqrt(max(1.0f - g.x * g.x, 0.0f)) + 0.00035f * angelo_noise(p * 210.0f), stone);
  r = mix(r, 0.78f, stone);

  float deepest = angelo_ss(s.ends.z * 1.2f, s.ends.x, d) * (1.0f - stone) * (1.0f - 0.7f * heap);
  float seen = deepest * mix(1.0f, 0.25f + 0.75f * angelo_ss(0.0f, 0.02f, a.deep), up);
  float thick = angelo_ss(0.0026f, 0.0018f, angelo_earth_thread(p, 6.0f)) * angelo_keep(0.004f, a.px);
  float fine = angelo_ss(0.00075f, 0.00045f, angelo_earth_thread(p, 31.0f)) * angelo_keep(0.0014f, a.px);
  c = mix(c, float3(0.27f, 0.185f, 0.110f) * (0.85f + 0.35f * angelo_noise(p * 300.0f)),
          0.80f * max(thick, fine) * seen);
  h += 0.0011f * thick * seen + 0.0003f * fine * seen;

  float lie = (1.0f - angelo_ss(0.0f, 0.012f, a.deep)) * up * (1.0f - a.wear) * (1.0f - heap) *
              angelo_keep(0.0025f, a.px);
  float bits = max(max(angelo_earth_stick(p.x + 0.4f * p.z, p.z - 0.4f * p.x, 2.5f),
                       angelo_earth_stick(p.z - 0.7f * p.x, p.x + 0.7f * p.z, 7.5f)),
                   angelo_earth_stick(0.3f * p.x - p.z, p.x + 0.3f * p.z, 5.5f));
  c = mix(c,
          mix(float3(0.23f, 0.150f, 0.080f), float3(0.33f, 0.27f, 0.165f), big.w) *
              (0.9f + 0.3f * angelo_noise(p * 90.0f)),
          0.75f * bits * lie);
  h += 0.0009f * bits * lie;

  float mat_f = angelo_ss(0.42f, 0.62f,
                          a.cover * 1.25f - 0.10f + 0.24f * angelo_fbm(float3(p.x * 6.5f, 3.5f, p.z * 6.5f))) *
                up * (1.0f - 0.85f * a.wear) * (1.0f - heap) * angelo_ss(0.045f, 0.012f, a.deep);
  if (mat_f > 0.0f) {
    bool moss = (a.earth == 0u);
    float f = moss ? 185.0f : 260.0f;
    float4 m = angelo_grains(p * float3(f, f * (moss ? 1.0f : 0.30f), f) + bend * 1.4f);
    float kt = angelo_keep(3.0f / f, a.px);
    float tuft = angelo_ss(0.0f, 0.55f, m.x);
    float area = angelo_noise(float3(p.x * 1.6f, 5.5f, p.z * 1.6f)) +
                 0.5f * angelo_noise(float3(p.x * 8.0f, 8.5f, p.z * 8.0f));
    float lit = mix(0.40f, tuft * (0.55f + 0.75f * m.y) + 0.10f, kt) * (1.0f + 0.30f * area);
    float3 green = mix(s.shade, s.lit, clamp(lit, 0.0f, 1.0f));
    green = mix(green, float3(0.24f, 0.19f, 0.085f),
                (moss ? 0.10f : 0.22f) * mix(0.325f, angelo_ss(0.60f, 0.75f, m.z), kt));
    c = mix(c, green, mat_f);
    h = mix(h, h * 0.3f + (moss ? 0.006f : 0.004f) * tuft * kt + 0.004f * area, mat_f);
    r = mix(r, 0.88f, mat_f);
  }

  float soak = angelo_ss(0.05f, 0.85f, max(a.sat, angelo_ss(0.0f, 0.001f, a.film)));
  c = mix(c, angelo_pow3(c, float3(1.12f)) * 0.66f, soak * (1.0f - 0.6f * mat_f));
  r = mix(r, 0.52f, soak * (1.0f - 0.5f * mat_f) * angelo_ss(0.4f, 1.0f, a.sat));
  if (a.film > 0.0f) {
    float level = a.film - 0.45f * size;
    float under = angelo_ss(-0.0004f, 0.0004f, level - h) * up;
    c = mix(c, mix(c * 0.72f, s.b * 0.9f, angelo_ss(0.0f, 0.03f, level - h)), under);
    h = mix(h, max(level, h), under);
    r = mix(r, 0.04f, under);
  }
  AngeloSolidRaw res;
  res.c = c;
  res.r = r;
  res.h = h;
  return res;
}

[[node]]
void node_tex_angelo_earth(float3 coordinates,
                           float3 normal_in,
                           float scale,
                           float depth,
                           float loose,
                           float saturation,
                           float water_film,
                           float wear,
                           float cover,
                           float min_footprint,
                           float earth_type,
                           [[resource_table]] KernelGlobals &kg,
                           const ShadingData &sd,
                           float4 &out_color,
                           float3 &out_normal,
                           float &out_roughness,
                           float &out_height)
{
  float sc = max(abs(scale), 1e-4f);
  float3 sp = coordinates * sc;
  float px = angelo_px_footprint(sp, max(min_footprint, 0.0001f), kg);
  float3 n_z = (dot(normal_in, normal_in) > 1e-8f) ? normalize(normal_in) : normalize(sd.N);

  AngeloEarthAt a;
  a.p = angelo_to_yup(sp);
  a.deep = max(depth, 0.0f);
  a.n = normalize(angelo_to_yup(n_z));
  a.px = px;
  a.earth = uint(clamp(int(earth_type + 0.5f), 0, 5));
  a.loose = max(loose, 0.0f);
  a.sat = clamp(saturation, 0.0f, 1.0f);
  a.film = max(water_film, 0.0f);
  a.wear = clamp(wear, 0.0f, 1.0f);
  a.cover = clamp(cover, 0.0f, 1.0f);

  AngeloSolidRaw w = angelo_earth_raw(a, a.p);
  float e = max(a.px, 0.00025f);
  float3 t = (abs(a.n.x) < 0.8f) ? float3(1.0f, 0.0f, 0.0f) : float3(0.0f, 1.0f, 0.0f);
  float3 u = normalize(t - a.n * dot(t, a.n));
  float3 v = cross(a.n, u);
  float hu = (angelo_earth_raw(a, a.p + u * e).h - w.h) / e;
  float hv = (angelo_earth_raw(a, a.p + v * e).h - w.h) / e;
  float3 n_yup = normalize(a.n - u * hu - v * hv);

  out_color = float4(clamp(w.c, float3(0.003f), float3(0.92f)), 1.0f);
  out_normal = normalize(angelo_to_zup(n_yup));
  out_roughness = clamp(w.r, 0.04f, 1.0f);
  out_height = w.h;
}
