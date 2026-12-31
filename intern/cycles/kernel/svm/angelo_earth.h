/* SPDX-FileCopyrightText: 2026 Andreas Xirtus (xirtus/Matsynth)
 * SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: MPL-2.0 */

/* Infinite-resolution procedural soil & earth SVM kernel ported from Matsynth earth.wgsl
 * (commit 8b407c5, MPL-2.0) for Cycles (CPU, Metal, CUDA, HIP, oneAPI). */

#pragma once

#include "kernel/svm/angelo_tools.h"

CCL_NAMESPACE_BEGIN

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
  float3 a, b, c, d, ends;
  float crumb;
  float3 stone;
  float stones;
  float3 shade;
  float crack;
  float3 lit;
};

ccl_device AngeloEarthProfile angelo_earth_profile(const uint e)
{
  const float3 grass0 = make_float3(0.026f, 0.044f, 0.012f);
  const float3 grass1 = make_float3(0.105f, 0.150f, 0.042f);
  const float3 turf0 = make_float3(0.040f, 0.050f, 0.018f);
  const float3 turf1 = make_float3(0.160f, 0.165f, 0.065f);
  AngeloEarthProfile pr;
  if (e == 0u) {
    pr.a = make_float3(0.034f, 0.022f, 0.014f); pr.b = make_float3(0.064f, 0.040f, 0.024f);
    pr.c = make_float3(0.165f, 0.098f, 0.050f); pr.d = make_float3(0.26f, 0.185f, 0.115f);
    pr.ends = make_float3(0.03f, 0.12f, 0.45f); pr.crumb = 0.0065f;
    pr.stone = make_float3(0.21f, 0.19f, 0.16f); pr.stones = 0.10f;
    pr.shade = make_float3(0.022f, 0.036f, 0.007f); pr.crack = 0.0f; pr.lit = make_float3(0.120f, 0.150f, 0.030f);
  }
  else if (e == 1u) {
    pr.a = make_float3(0.080f, 0.056f, 0.035f); pr.b = make_float3(0.084f, 0.058f, 0.038f);
    pr.c = make_float3(0.185f, 0.125f, 0.075f); pr.d = make_float3(0.29f, 0.22f, 0.145f);
    pr.ends = make_float3(0.02f, 0.22f, 0.60f); pr.crumb = 0.0060f;
    pr.stone = make_float3(0.25f, 0.22f, 0.18f); pr.stones = 0.07f;
    pr.shade = grass0; pr.crack = 0.25f; pr.lit = grass1;
  }
  else if (e == 2u) {
    pr.a = make_float3(0.034f, 0.024f, 0.017f); pr.b = make_float3(0.048f, 0.033f, 0.023f);
    pr.c = make_float3(0.150f, 0.100f, 0.060f); pr.d = make_float3(0.27f, 0.20f, 0.13f);
    pr.ends = make_float3(0.05f, 0.38f, 0.70f); pr.crumb = 0.0070f;
    pr.stone = make_float3(0.24f, 0.21f, 0.18f); pr.stones = 0.03f;
    pr.shade = grass0; pr.crack = 0.0f; pr.lit = grass1;
  }
  else if (e == 3u) {
    pr.a = make_float3(0.120f, 0.072f, 0.043f); pr.b = make_float3(0.155f, 0.083f, 0.046f);
    pr.c = make_float3(0.30f, 0.130f, 0.060f); pr.d = make_float3(0.35f, 0.200f, 0.110f);
    pr.ends = make_float3(0.015f, 0.10f, 0.55f); pr.crumb = 0.0110f;
    pr.stone = make_float3(0.27f, 0.20f, 0.15f); pr.stones = 0.03f;
    pr.shade = turf0; pr.crack = 1.0f; pr.lit = turf1;
  }
  else if (e == 4u) {
    pr.a = make_float3(0.150f, 0.115f, 0.077f); pr.b = make_float3(0.185f, 0.140f, 0.092f);
    pr.c = make_float3(0.33f, 0.245f, 0.150f); pr.d = make_float3(0.42f, 0.33f, 0.22f);
    pr.ends = make_float3(0.02f, 0.16f, 0.50f); pr.crumb = 0.0028f;
    pr.stone = make_float3(0.33f, 0.28f, 0.22f); pr.stones = 0.05f;
    pr.shade = turf0; pr.crack = 0.0f; pr.lit = turf1;
  }
  else {
    pr.a = make_float3(0.078f, 0.058f, 0.040f); pr.b = make_float3(0.120f, 0.092f, 0.067f);
    pr.c = make_float3(0.34f, 0.290f, 0.220f); pr.d = make_float3(0.62f, 0.60f, 0.53f);
    pr.ends = make_float3(0.02f, 0.14f, 0.32f); pr.crumb = 0.0065f;
    pr.stone = make_float3(0.60f, 0.58f, 0.52f); pr.stones = 0.26f;
    pr.shade = turf0; pr.crack = 0.0f; pr.lit = turf1;
  }
  return pr;
}

ccl_device float angelo_earth_thread(const float3 p, const float f)
{
  const float n0 = angelo_noise(p * f);
  const float n1 = angelo_noise(p * f + make_float3(19.7f, 7.3f, 41.1f));
  return sqrtf(n0 * n0 + n1 * n1) / (1.7f * f);
}

ccl_device float3 angelo_earth_pebble(const float3 p, const float f, const float share)
{
  const float3 q = p * f;
  const float3 i = angelo_floor3(q);
  const int3 c = make_int3(int(i.x), int(i.y), int(i.z));
  float3 best = make_float3(9.0f, 0.0f, 0.0f);
  const float bump = 1.0f + 0.20f * angelo_noise(q * 3.1f) + 0.10f * angelo_noise(q * 7.7f);
  for (int k = 0; k < 27; k++) {
    const int ox = (k % 3) - 1;
    const int oy = ((k / 3) % 3) - 1;
    const int oz = (k / 9) - 1;
    const uint id = angelo_hash(c.x + ox, c.y + oy, c.z + oz);
    if (angelo_unit(id) > share) { continue; }
    const float3 r = angelo_three((id * 0x9e3779b1u) ^ (id >> 13u));
    const float3 t = angelo_three((id * 0x85ebca6bu) ^ (id >> 11u));
    const float3 d = q - i - make_float3(float(ox), float(oy), float(oz)) - r;
    const float sn = sinf(t.x * 6.2831853f);
    const float cs = cosf(t.x * 6.2831853f);
    const float3 e = make_float3(d.x * cs + d.z * sn, (d.z * cs - d.x * sn) / mix(0.58f, 0.95f, t.z), d.y / 0.62f);
    const float l = len(e) / mix(0.20f, 0.52f, t.y) * bump;
    if (l < best.x) { best = make_float3(l, r.x, r.y); }
  }
  return best;
}

ccl_device float2 angelo_earth_site(const float2 i, const int ox, const int oy, const float2 x)
{
  const float3 r = angelo_three(angelo_hash(int(i.x) + ox, 77, int(i.y) + oy));
  return make_float2(i.x + float(ox) + 0.12f + 0.76f * r.x - x.x,
                     i.y + float(oy) + 0.12f + 0.76f * r.y - x.y);
}

ccl_device float angelo_earth_plates(const float2 x)
{
  const float2 i = angelo_floor2(x);
  float2 near_pt = make_float2(0.0f, 0.0f);
  float least = 9.0f;
  for (int k = 0; k < 9; k++) {
    const float2 q = angelo_earth_site(i, (k % 3) - 1, (k / 3) - 1, x);
    const float d2 = dot(q, q);
    if (d2 < least) { least = d2; near_pt = q; }
  }
  float edge = 9.0f;
  for (int k = 0; k < 25; k++) {
    const float2 q = angelo_earth_site(i, (k % 5) - 2, (k / 5) - 2, x);
    const float2 u = q - near_pt;
    const float l = len(u);
    if (l > 1e-4f) { edge = fminf(edge, dot(0.5f * (q + near_pt), u) / l); }
  }
  return edge;
}

ccl_device_inline float angelo_earth_dome(const float4 g) { return angelo_ss(0.0f, 0.5f, g.x); }
ccl_device_inline float angelo_earth_pit(const float4 g, const float least, const float mean, const float k)
{
  return mix(mean, mix(least, 1.0f, angelo_ss(0.0f, 0.32f, g.x)), k);
}
ccl_device_inline float angelo_earth_stick(const float u, const float v, const float z)
{
  return angelo_ss(0.42f, 0.56f, angelo_noise(make_float3(u * 46.0f, z, v * 460.0f)));
}

ccl_device float2 angelo_earth_layer(
    const float2 below, const float3 p, const float n, const float f, const float share, const float mean, const float px)
{
  const float k = angelo_keep(0.8f / f, px);
  if (k <= 0.0f) { return below; }
  const float3 q = angelo_earth_pebble(p + n * make_float3(5.3f, 2.9f, 7.1f), f, share);
  const float g = q.x / 1.6f;
  const float on = angelo_ss(1.0f, 0.92f, g);
  const float under = 1.0f - 0.45f * angelo_ss(1.25f, 1.0f, g);
  const float own = (0.78f + 0.44f * q.y) * (1.0f - 0.45f * angelo_ss(0.50f, 1.0f, g));
  const float t = mix(below.x * under, own * mix(1.0f, below.x, 0.55f), on);
  const float l = mix(below.y, (0.50f * sqrtf(fmaxf(1.0f - g * g, 0.0f)) + 0.05f) / f + 0.45f * below.y, on);
  return mix(below, make_float2(t / mean, l), k);
}

ccl_device float2 angelo_earth_lumps(const float3 p, const float size, const float px)
{
  const float grit = angelo_noise(p * (2.6f / size)) * angelo_keep(0.4f * size, px);
  float2 w = make_float2(1.0f + 0.30f * grit, 0.10f * size * grit);
  w = angelo_earth_layer(w, p, 0.0f, 1.10f / size, 1.0f, 0.8529f, px);
  w = angelo_earth_layer(w, p, 1.0f, 0.42f / size, 0.85f, 0.8674f, px);
  w = angelo_earth_layer(w, p, 2.0f, 0.20f / size, 0.45f, 0.9204f, px);
  return make_float2(w.x, w.y - 0.6f * size);
}

ccl_device AngeloSolidRaw angelo_earth_raw(const AngeloEarthAt a, const float3 p)
{
  const AngeloEarthProfile s = angelo_earth_profile(a.earth);
  const float up = angelo_ss(0.35f, 0.75f, a.n.y);
  const float heap = angelo_ss(0.4f, 7.0f, a.loose);
  const float hard = a.wear * (1.0f - heap);

  const float d0 = fmaxf(a.deep + a.p.y - p.y, 0.0f);
  const float d = d0 * (1.0f + 0.30f * angelo_noise(p * 2.9f)) +
                  0.10f * s.ends.x * angelo_noise(p * 40.0f) +
                  0.02f * angelo_ss(0.02f, 0.15f, d0) * angelo_fbm(p * 11.0f);
  float3 c = mix(s.a, s.b, angelo_ss(s.ends.x * 0.5f, s.ends.x * 1.5f, d));
  c = mix(c, s.c, angelo_ss(s.ends.y * 0.82f, s.ends.y * 1.18f, d));
  c = mix(c, s.d, angelo_ss(s.ends.z * 0.84f, s.ends.z * 1.16f, d));
  c = mix(c, mix(c, s.c, 0.18f) * 1.10f, heap);
  c *= 1.0f + 0.16f * angelo_fbm(p * 4.3f);

  const float3 bend = make_float3(angelo_noise(p * 60.0f),
                                  angelo_noise(p * 60.0f + make_float3(31.0f, 0.0f, 0.0f)),
                                  angelo_noise(p * 60.0f + make_float3(0.0f, 57.0f, 0.0f))) * 0.35f;
  const float size = s.crumb;
  const float kb = angelo_keep(3.0f * size, a.px);
  const float km = angelo_keep(1.1f * size, a.px);
  const float ks = angelo_keep(0.36f * size, a.px);
  float4 big = make_float4(0.0f, 0.0f, 0.0f, 0.0f);
  float4 mid = big;
  float4 sml = big;
  if (heap < 1.0f) {
    if (kb > 0.0f) { big = angelo_grains(p * (0.30f / size) + bend); }
    if (km > 0.0f) { mid = angelo_grains(p * (0.85f / size) + bend); }
    if (ks > 0.0f) { sml = angelo_grains(p * (2.7f / size)); }
  }
  const float open_f = (1.0f - 0.85f * hard) *
                       (1.0f - 0.65f * s.crack * up * (1.0f - heap) * angelo_ss(0.6f, 0.2f, a.sat));
  const float rough = open_f * fmaxf(mix(0.55f, 1.0f, angelo_ss(-0.4f, 0.4f, angelo_noise(p * 13.0f))), heap);
  float h = rough * size *
            (0.85f * (angelo_earth_dome(big) * (0.5f + big.y) - 0.35f) * kb +
             0.42f * (angelo_earth_dome(mid) * (0.4f + mid.y) - 0.3f) * km +
             0.13f * (angelo_earth_dome(sml) - 0.4f) * ks);
  const float shade = angelo_earth_pit(big, 0.62f, 0.816f, kb) *
                      angelo_earth_pit(mid, 0.58f, 0.797f, km) *
                      angelo_earth_pit(sml, 0.72f, 0.865f, ks) / 0.729f;
  float tone = mix(1.0f, shade * (1.0f + 0.24f * (big.z - 0.5f) * kb + 0.30f * (mid.z - 0.5f) * km), 0.30f + 0.70f * rough);
  if (heap > 0.0f) {
    const float2 l = angelo_earth_lumps(p, size, a.px);
    tone = mix(tone, l.x, heap);
    h = mix(h, l.y, heap);
  }
  c *= tone * (1.0f + 0.09f * hard);
  float r = mix(0.96f, 0.80f, hard);

  const float dry = angelo_ss(0.45f, 0.10f, a.sat) * s.crack * up * (1.0f - heap) *
                    angelo_ss(0.30f, 0.05f, a.deep) * angelo_keep(0.012f, a.px);
  if (dry > 0.0f) {
    const float2 pxz = make_float2(p.x, p.z) * 11.0f +
                       0.10f * make_float2(angelo_noise(p * 38.0f), angelo_noise(p * 38.0f + make_float3(31.0f, 0.0f, 0.0f)));
    const float gap = angelo_earth_plates(pxz);
    const float line = angelo_ss(0.050f, 0.018f, gap) * dry * angelo_ss(-0.55f, 0.1f, angelo_noise(p * 3.1f));
    c *= 1.0f - 0.80f * line;
    h -= 0.007f * line;
  }

  const float share = s.stones * (0.5f + 2.2f * angelo_ss(0.05f, s.ends.z, d));
  float3 g1 = make_float3(9.0f, 0.5f, 0.5f);
  float3 g2 = g1;
  if (angelo_keep(0.5f / 21.0f, a.px) > 0.0f) { g1 = angelo_earth_pebble(p, 21.0f, share); }
  if (angelo_keep(0.5f / 52.0f, a.px) > 0.0f) {
    g2 = angelo_earth_pebble(p + make_float3(3.7f, 1.9f, 8.3f), 52.0f, 1.4f * share);
  }
  const bool first = g1.x < g2.x;
  const float3 g = first ? g1 : g2;
  const float wide = first ? (1.0f / 21.0f) : (1.0f / 52.0f);
  const float kw = angelo_keep(0.5f * wide, a.px);
  const float stone = angelo_ss(1.0f, 0.94f, g.x) * kw;
  const float face = 1.0f + 0.10f * angelo_noise(p * 170.0f) +
                     0.14f * angelo_noise(p * 700.0f) * angelo_keep(0.0014f, a.px) + 0.45f * (g.y - 0.5f);
  const float3 rock = s.stone * face * make_float3(1.0f + 0.16f * (g.z - 0.5f), 1.0f, 1.0f - 0.22f * (g.z - 0.5f));
  const float clean = 0.90f - 0.45f * angelo_ss(0.55f, 1.0f, g.x) - 0.35f * angelo_ss(-0.1f, 0.5f, angelo_noise(p * 75.0f));
  c = mix(c, rock, stone * clean);
  c *= 1.0f - 0.42f * angelo_ss(1.25f, 1.0f, g.x) * (1.0f - stone) * kw;
  h = mix(h, wide * 0.17f * sqrtf(fmaxf(1.0f - g.x * g.x, 0.0f)) + 0.00035f * angelo_noise(p * 210.0f), stone);
  r = mix(r, 0.78f, stone);

  const float deepest = angelo_ss(s.ends.z * 1.2f, s.ends.x, d) * (1.0f - stone) * (1.0f - 0.7f * heap);
  const float seen = deepest * mix(1.0f, 0.25f + 0.75f * angelo_ss(0.0f, 0.02f, a.deep), up);
  const float thick = angelo_ss(0.0026f, 0.0018f, angelo_earth_thread(p, 6.0f)) * angelo_keep(0.004f, a.px);
  const float fine = angelo_ss(0.00075f, 0.00045f, angelo_earth_thread(p, 31.0f)) * angelo_keep(0.0014f, a.px);
  c = mix(c, make_float3(0.27f, 0.185f, 0.110f) * (0.85f + 0.35f * angelo_noise(p * 300.0f)), 0.80f * fmaxf(thick, fine) * seen);
  h += 0.0011f * thick * seen + 0.0003f * fine * seen;

  const float lie = (1.0f - angelo_ss(0.0f, 0.012f, a.deep)) * up * (1.0f - a.wear) * (1.0f - heap) * angelo_keep(0.0025f, a.px);
  const float bits = fmaxf(fmaxf(angelo_earth_stick(p.x + 0.4f * p.z, p.z - 0.4f * p.x, 2.5f),
                                 angelo_earth_stick(p.z - 0.7f * p.x, p.x + 0.7f * p.z, 7.5f)),
                           angelo_earth_stick(0.3f * p.x - p.z, p.x + 0.3f * p.z, 5.5f));
  c = mix(c, mix(make_float3(0.23f, 0.150f, 0.080f), make_float3(0.33f, 0.27f, 0.165f), big.w) * (0.9f + 0.3f * angelo_noise(p * 90.0f)), 0.75f * bits * lie);
  h += 0.0009f * bits * lie;

  const float mat_f = angelo_ss(0.42f, 0.62f, a.cover * 1.25f - 0.10f + 0.24f * angelo_fbm(make_float3(p.x * 6.5f, 3.5f, p.z * 6.5f))) *
                      up * (1.0f - 0.85f * a.wear) * (1.0f - heap) * angelo_ss(0.045f, 0.012f, a.deep);
  if (mat_f > 0.0f) {
    const bool moss = (a.earth == 0u);
    const float f = moss ? 185.0f : 260.0f;
    const float4 m = angelo_grains(make_float3(p.x * f, p.y * f * (moss ? 1.0f : 0.30f), p.z * f) + bend * 1.4f);
    const float kt = angelo_keep(3.0f / f, a.px);
    const float tuft = angelo_ss(0.0f, 0.55f, m.x);
    const float area = angelo_noise(make_float3(p.x * 1.6f, 5.5f, p.z * 1.6f)) + 0.5f * angelo_noise(make_float3(p.x * 8.0f, 8.5f, p.z * 8.0f));
    const float lit = mix(0.40f, tuft * (0.55f + 0.75f * m.y) + 0.10f, kt) * (1.0f + 0.30f * area);
    float3 green = mix(s.shade, s.lit, clamp(lit, 0.0f, 1.0f));
    green = mix(green, make_float3(0.24f, 0.19f, 0.085f), (moss ? 0.10f : 0.22f) * mix(0.325f, angelo_ss(0.60f, 0.75f, m.z), kt));
    c = mix(c, green, mat_f);
    h = mix(h, h * 0.3f + (moss ? 0.006f : 0.004f) * tuft * kt + 0.004f * area, mat_f);
    r = mix(r, 0.88f, mat_f);
  }

  const float soak = angelo_ss(0.05f, 0.85f, fmaxf(a.sat, angelo_ss(0.0f, 0.001f, a.film)));
  c = mix(c, angelo_pow3(c, make_float3(1.12f, 1.12f, 1.12f)) * 0.66f, soak * (1.0f - 0.6f * mat_f));
  r = mix(r, 0.52f, soak * (1.0f - 0.5f * mat_f) * angelo_ss(0.4f, 1.0f, a.sat));
  if (a.film > 0.0f) {
    const float level = a.film - 0.45f * size;
    const float under = angelo_ss(-0.0004f, 0.0004f, level - h) * up;
    c = mix(c, mix(c * 0.72f, s.b * 0.9f, angelo_ss(0.0f, 0.03f, level - h)), under);
    h = mix(h, fmaxf(level, h), under);
    r = mix(r, 0.04f, under);
  }
  AngeloSolidRaw out;
  out.c = c; out.r = r; out.h = h;
  return out;
}

ccl_device_noinline void svm_node_tex_angelo_earth(const ccl_private ShaderData *sd,
                                                   const uint32_t path_flag,
                                                   ccl_private float *ccl_restrict stack,
                                                   const ccl_global SVMNodeTexAngeloEarth &ccl_restrict node)
{
  const float3 co = stack_load_float3(stack, node.coordinates);
  const float3 n_in = stack_load(stack, node.normal);
  const float sc = fmaxf(fabsf(stack_load(stack, node.scale)), 1e-4f);
  const float min_fp = fmaxf(stack_load(stack, node.min_footprint), 0.0001f);
  const float3 sp = co * sc;
  const float3 n_z = (dot(n_in, n_in) > 1e-8f) ? normalize(n_in) : sd->N;

  AngeloEarthAt a;
  a.p = angelo_to_yup(sp);
  a.deep = fmaxf(stack_load(stack, node.depth), 0.0f);
  a.n = normalize(angelo_to_yup(n_z));
  a.px = angelo_svm_px(sd, path_flag, sc, min_fp);
  a.earth = uint(clamp(node.earth_type, 0, 5));
  a.loose = fmaxf(stack_load(stack, node.loose), 0.0f);
  a.sat = clamp(stack_load(stack, node.saturation), 0.0f, 1.0f);
  a.film = fmaxf(stack_load(stack, node.water_film), 0.0f);
  a.wear = clamp(stack_load(stack, node.wear), 0.0f, 1.0f);
  a.cover = clamp(stack_load(stack, node.cover), 0.0f, 1.0f);

  const AngeloSolidRaw w = angelo_earth_raw(a, a.p);
  if (stack_valid(node.color_offset)) {
    stack_store_float3(stack, node.color_offset, clamp(w.c, make_float3(0.003f, 0.003f, 0.003f), make_float3(0.92f, 0.92f, 0.92f)));
  }
  if (stack_valid(node.normal_offset)) {
    const float e = fmaxf(a.px, 0.00025f);
    const float3 t = (fabsf(a.n.x) < 0.8f) ? make_float3(1.0f, 0.0f, 0.0f) : make_float3(0.0f, 1.0f, 0.0f);
    const float3 u = normalize(t - a.n * dot(t, a.n));
    const float3 v = cross(a.n, u);
    const float hu = (angelo_earth_raw(a, a.p + u * e).h - w.h) / e;
    const float hv = (angelo_earth_raw(a, a.p + v * e).h - w.h) / e;
    stack_store_float3(stack, node.normal_offset, normalize(angelo_to_zup(normalize(a.n - u * hu - v * hv))));
  }
  if (stack_valid(node.roughness_offset)) {
    stack_store_float(stack, node.roughness_offset, clamp(w.r, 0.04f, 1.0f));
  }
  if (stack_valid(node.height_offset)) {
    stack_store_float(stack, node.height_offset, w.h);
  }
}

CCL_NAMESPACE_END
