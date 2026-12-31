/* SPDX-FileCopyrightText: 2026 Andreas Xirtus (xirtus/Matsynth)
 * SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: MPL-2.0 */

/* Infinite-resolution 3D procedural solid materials (all 27 Matsynth solids, Finished/Sawn/Broken,
 * burn/wet/wear) ported from Matsynth solid.wgsl (commit 8b407c5, MPL-2.0) for Cycles SVM. */

#pragma once

#include "kernel/svm/angelo_tools.h"

CCL_NAMESPACE_BEGIN

struct AngeloSolidAt {
  float3 p;
  float3 n;
  float3 half_sz;
  float3 tint;
  uint matter;
  uint seed;
  uint face;
  float px;
  float burn;
  float wet;
  float wear;
};

struct AngeloWoodSpec {
  float3 early, late, knot;
  float ring, band, fall, pores, rays, knots;
};

ccl_device AngeloWoodSpec angelo_solid_pine()
{
  AngeloWoodSpec w;
  w.early = make_float3(0.62f, 0.41f, 0.205f); w.late = make_float3(0.40f, 0.195f, 0.070f);
  w.knot = make_float3(0.135f, 0.055f, 0.020f);
  w.ring = 0.0034f; w.band = 0.62f; w.fall = 0.03f; w.pores = 0.0f; w.rays = 0.0f; w.knots = 2.6f;
  return w;
}

ccl_device AngeloWoodSpec angelo_solid_oak()
{
  AngeloWoodSpec w;
  w.early = make_float3(0.33f, 0.185f, 0.082f); w.late = make_float3(0.46f, 0.275f, 0.135f);
  w.knot = make_float3(0.12f, 0.055f, 0.024f);
  w.ring = 0.0026f; w.band = 0.55f; w.fall = 0.10f; w.pores = 1.0f; w.rays = 1.0f; w.knots = 0.25f;
  return w;
}

ccl_device AngeloWoodSpec angelo_solid_maple()
{
  AngeloWoodSpec w;
  w.early = make_float3(0.60f, 0.42f, 0.26f); w.late = make_float3(0.50f, 0.32f, 0.175f);
  w.knot = make_float3(0.22f, 0.11f, 0.05f);
  w.ring = 0.0030f; w.band = 0.30f; w.fall = 0.04f; w.pores = 0.12f; w.rays = 0.35f; w.knots = 0.15f;
  return w;
}

ccl_device_inline float3 angelo_solid_o3(const uint s)
{
  return make_float3(angelo_own(s, 1), angelo_own(s, 2), angelo_own(s, 3)) * 50.0f;
}

ccl_device_inline float angelo_solid_edge_near(const AngeloSolidAt a, const float3 p)
{
  const float3 an = angelo_abs3(a.n);
  const float3 d = a.half_sz - angelo_abs3(p);
  const float ex = (an.x < 0.7f) ? d.x : 9.0f;
  const float ey = (an.y < 0.7f) ? d.y : 9.0f;
  const float ez = (an.z < 0.7f) ? d.z : 9.0f;
  return fminf(ex, fminf(ey, ez));
}

ccl_device_inline bool angelo_solid_is_metal(const uint m) { return m >= 19u && m <= 22u; }

ccl_device AngeloSolidRaw angelo_solid_wood(
    const AngeloWoodSpec w, const uint s, const float thick, const float px, const float3 p)
{
  const float3 off = make_float3(angelo_own(s, 1), angelo_own(s, 2), angelo_own(s, 3)) * 90.0f;
  const float away = mix(0.015f, 0.13f, angelo_own(s, 4)) + thick;
  const float turn = (angelo_own(s, 5) - 0.5f) * 2.4f;
  const float x = p.x;
  const float bow = 0.006f * angelo_noise(make_float3(x * 1.7f + off.x, off.y, 0.5f));
  const float y = p.y - away * sinf(turn) - (angelo_own(s, 6) - 0.5f) * 0.05f * x - bow;
  const float z = p.z + away * cosf(turn) - (angelo_own(s, 7) - 0.5f) * 0.07f * x - 0.7f * bow;
  float r = fmaxf(sqrtf(y * y + z * z), 1e-5f);
  const float cy = y / r;
  const float cz = z / r;

  float knot = 0.0f;
  float knot_ring = 0.0f;
  const float gap = 1.0f / fmaxf(w.knots, 1e-4f);
  const int kx = int(floorf((x + off.z) / gap));
  for (int k = -1; k <= 1; k++) {
    const uint h = angelo_hash(kx + k, int(s), 91);
    const float3 q = angelo_three(h);
    const float at = float(kx + k) * gap + gap * q.x - off.z;
    const float2 dir = make_float2(cosf(q.y * 6.2831853f), sinf(q.y * 6.2831853f));
    const float along = y * dir.x + z * dir.y;
    if (along <= 0.0f) { continue; }
    const float size = mix(0.004f, 0.012f, q.z) * fminf(along / 0.06f, 1.3f);
    const float side = y * dir.y - z * dir.x;
    const float dx = x - at - 0.35f * along;
    const float wob = 1.0f + 0.22f * angelo_noise(make_float3(dx * 90.0f, side * 90.0f, float(h) * 1e-8f));
    const float d = sqrtf(dx * dx * 0.55f + side * side) * wob;
    const float e = d / (1.9f * size);
    r += 1.9f * size * expf(-e * e);
    const float inside = angelo_ss(size * 1.08f, size * 0.90f, d);
    if (inside > knot) { knot = inside; knot_ring = d / 0.0011f; }
  }

  const float wave = angelo_noise(make_float3(x * 2.2f + off.x, cy * 2.0f + off.y, cz * 2.0f)) * 1.1f +
                     angelo_noise(make_float3(x * 9.0f + off.y, cy * 7.0f, cz * 7.0f + off.z)) * 0.22f;
  float t = r / w.ring + wave;
  t += 0.9f * angelo_noise(make_float3(t * 0.23f, off.z, 3.5f));
  const float year = floorf(t);
  const float f = t - year;
  const float good = angelo_unit(angelo_hash(int(year), int(s), 17));
  float late = angelo_ss(1.0f - w.band * mix(0.7f, 1.25f, good), 1.0f - w.fall, f) *
               angelo_ss(1.0f, 1.0f - w.fall, f);
  late = mix(w.band * 0.42f, late, angelo_keep(w.ring, px)) * mix(0.65f, 1.0f, good);
  float3 c = mix(w.early, w.late, late);
  float h = late * 0.00002f;

  const float fibre = angelo_noise(make_float3(x * 9.0f + off.x, p.y * 1500.0f + off.y, p.z * 1500.0f)) * angelo_keep(0.0007f, px) +
                      0.8f * angelo_noise(make_float3(x * 4.0f + off.z, p.y * 420.0f, p.z * 420.0f + off.x)) * angelo_keep(0.0024f, px);
  const float streak = angelo_noise(make_float3(x * 1.6f + off.y, p.y * 130.0f + off.z, p.z * 130.0f));
  c *= 1.0f + 0.085f * fibre + 0.055f * streak;
  h += 0.000006f * fibre;

  const float around = atan2f(cy, cz) * fmaxf(r, 0.02f);
  if (w.pores > 0.0f) {
    const float row = (w.pores > 0.5f) ? angelo_ss(0.42f, 0.10f, f) : 1.0f;
    const float kp = angelo_keep(0.0005f, px);
    const float tube = angelo_ss(0.16f, 0.46f, angelo_noise(make_float3(x * 62.0f + off.y, r * 2600.0f, around * 2600.0f))) * row * w.pores;
    c *= 1.0f - 0.52f * mix(0.22f * row * w.pores, tube, kp);
    const float tick = angelo_ss(0.05f, 0.5f, angelo_noise(make_float3(x * 34.0f + off.z, r * 900.0f, around * 900.0f))) * row * w.pores * angelo_keep(0.0011f, px);
    c *= 1.0f - 0.26f * tick;
    h -= 0.00005f * tube * kp;
  }
  if (w.rays > 0.0f) {
    const float fleck = angelo_ss(0.38f, 0.60f, angelo_noise(make_float3(x * 40.0f + off.x, r * 95.0f, around * 1500.0f))) * w.rays * angelo_keep(0.0007f, px);
    c = mix(c, (w.late + make_float3(0.05f, 0.05f, 0.04f)) * 1.05f, 0.42f * fleck);
  }
  c *= 1.0f + 0.24f * (angelo_own(s, 8) - 0.5f) + 0.07f * angelo_noise(make_float3(x * 3.0f + off.z, p.y * 14.0f, p.z * 14.0f));
  c.z *= 1.0f + 0.16f * (angelo_own(s, 9) - 0.5f);

  if (knot > 0.0f) {
    const float rings = 0.5f + 0.5f * sinf(knot_ring * 3.14159265f + 2.0f * angelo_noise(p * 160.0f));
    c = mix(c, mix(w.knot, (w.knot + w.late) * 0.62f, rings * 0.55f), knot * 0.92f);
    c *= 1.0f - 0.45f * knot * (1.0f - knot) * 4.0f;
    h += knot * 0.00003f;
  }
  AngeloSolidRaw out; out.c = c; out.r = 0.62f - 0.06f * late; out.h = h;
  return out;
}

ccl_device AngeloSolidRaw angelo_solid_worked(const AngeloSolidAt a, const float3 p, AngeloSolidRaw w)
{
  const float end_f = fabsf(a.n.x);
  if (a.face == 1u) {
    const float run = (end_f > 0.7f) ? (p.y + p.z * p.z * 0.8f) : (p.x + p.y * p.y * 0.9f);
    const float mark = angelo_noise(make_float3(run * 420.0f, angelo_own(a.seed, 21) * 50.0f, 0.5f)) +
                       0.5f * angelo_noise(make_float3(run * 1100.0f, 9.5f, angelo_own(a.seed, 22) * 50.0f));
    w.h += 0.00005f * mark * angelo_keep(0.0024f, a.px);
    w.c *= (0.93f + 0.05f * mark) * mix(1.0f, 0.72f, angelo_ss(0.5f, 0.9f, end_f));
    w.r = 0.86f;
  }
  else if (a.face == 2u) {
    const float o = angelo_own(a.seed, 23) * 40.0f;
    const float4 g = angelo_grains(make_float3(p.x * 7.0f + o, p.y * 260.0f + 0.8f * angelo_noise(make_float3(o, p.y * 300.0f, p.z * 300.0f)), p.z * 330.0f));
    const float4 fine = angelo_grains(make_float3(p.x * 16.0f + o, p.y * 520.0f, p.z * 700.0f));
    const float tear = angelo_noise(make_float3(p.x * 14.0f, p.y * 95.0f + o, p.z * 95.0f));
    w.h += (0.0030f * tear + 0.0017f * (g.y - 0.5f) * angelo_ss(0.0f, 0.25f, g.x) +
            0.0011f * (fine.y - 0.5f) * angelo_ss(0.0f, 0.2f, fine.x)) * angelo_keep(0.002f, a.px);
    const float shade = (1.0f + 0.28f * tear + 0.30f * (g.y - 0.5f) + 0.22f * (fine.y - 0.5f)) *
                        mix(0.84f, 1.0f, angelo_ss(0.0f, 0.14f, g.x));
    w.c = mix(w.c, make_float3(0.62f, 0.45f, 0.26f), 0.25f) * shade;
    w.r = 0.93f;
  }
  return w;
}

ccl_device_inline AngeloSolidRaw angelo_solid_varnish(const AngeloSolidRaw w, const float rough, const float fill)
{
  AngeloSolidRaw out;
  out.c = angelo_pow3(w.c, make_float3(1.12f, 1.12f, 1.12f)) * 1.02f;
  out.r = rough;
  out.h = w.h * (1.0f - fill);
  return out;
}

ccl_device AngeloSolidRaw angelo_solid_paint(const AngeloSolidAt a, const float3 p, const float under, const bool brush)
{
  const float o = angelo_own(a.seed, 31) * 40.0f;
  float h = 0.0f;
  float w = 0.0019f;
  if (brush) {
    h = 0.000010f * (angelo_noise(make_float3(p.x * 7.0f + o, p.y * 900.0f, p.z * 900.0f)) +
                     0.6f * angelo_noise(make_float3(p.x * 3.0f, p.y * 2100.0f + o, p.z * 2100.0f)));
    w = 0.0011f;
  }
  else {
    h = 0.000045f * (angelo_noise(make_float3(p.x * 520.0f + o, p.y * 520.0f, 1.5f)) +
                     0.6f * angelo_noise(make_float3(p.x * 1150.0f, p.y * 1150.0f + o, 7.5f)));
  }
  const float dirt = 0.5f * angelo_fbm(make_float3(p.x * 3.0f + o, p.y * 3.0f, p.z * 3.0f));
  AngeloSolidRaw out; out.c = a.tint * (1.0f + 0.035f * dirt); out.r = 0.42f + 0.05f * dirt; out.h = h * angelo_keep(w, a.px) + under;
  return out;
}

ccl_device AngeloSolidRaw angelo_solid_osb(const AngeloSolidAt a, const float3 p)
{
  const float2 o = make_float2(angelo_own(a.seed, 1), angelo_own(a.seed, 2)) * 60.0f;
  const float flat_f = fabsf(a.n.z);
  float3 c = make_float3(0.42f, 0.26f, 0.135f);
  float h = -0.0006f;
  float top = -1.0f;
  const float core = angelo_ss(0.0f, 0.004f, a.half_sz.z - fabsf(p.z));
  const int ply = int(floorf(p.z / 0.0007f));
  const int qx0 = int(floorf((p.x + o.x) / 0.065f));
  const int qy0 = int(floorf((p.y + o.y) / 0.032f));
  for (int layer = 0; layer < 6; layer++) {
    for (int k = 0; k < 9; k++) {
      const int l = (flat_f > 0.5f) ? layer : (layer + ply * 6);
      const int gx = qx0 + (k % 3) - 1;
      const int gy = qy0 + (k / 3) - 1;
      const uint id = angelo_hash(gx, gy, l * 131 + int(a.seed) % 977);
      const float3 q = angelo_three(id);
      const float3 e = angelo_three((id * 0x9e3779b1u) ^ (id >> 11u));
      const float turn = (q.z - 0.5f) * mix(1.1f, 3.1f, core);
      const float dx = p.x + o.x - (float(gx) + q.x) * 0.065f;
      const float dy = p.y + o.y - (float(gy) + q.y) * 0.032f;
      const float sn = sinf(turn); const float cs = cosf(turn);
      const float u = dx * cs + dy * sn; const float v = dy * cs - dx * sn;
      const float lu = mix(0.022f, 0.056f, e.x); const float lv = mix(0.0016f, 0.0115f, e.y * e.y);
      const float over = e.z + float(layer) * 0.35f;
      if (over <= top || fabsf(u) > lu + 0.006f || fabsf(v) > lv + 0.002f) { continue; }
      const float ragged = 0.0045f * angelo_noise(make_float3(v * 130.0f, float(l) * 7.7f, e.z * 30.0f)) +
                           0.0012f * angelo_noise(make_float3(v * 900.0f, 4.5f, e.z * 30.0f));
      const float edge = fminf(lu - fabsf(u) + ragged, lv - fabsf(v) + 0.0012f * angelo_noise(make_float3(u * 45.0f, 3.3f, e.x * 50.0f)));
      if (edge > 0.0f) {
        top = over;
        const float grain = angelo_noise(make_float3(u * 14.0f + q.x * 50.0f, v * 900.0f, 0.5f)) * angelo_keep(0.0011f, a.px) +
                            0.9f * angelo_noise(make_float3(u * 6.0f, v * 260.0f, e.y * 40.0f));
        const float kind = e.x * 0.55f + q.y * 0.45f;
        float3 base = mix(make_float3(0.66f, 0.46f, 0.255f), make_float3(0.52f, 0.285f, 0.145f), angelo_ss(0.35f, 0.65f, kind));
        base = mix(base, make_float3(0.27f, 0.125f, 0.065f), angelo_ss(0.84f, 0.92f, kind));
        const float stain = angelo_noise(make_float3(u * 22.0f + q.x * 90.0f, v * 75.0f, e.z * 60.0f));
        c = base * ((1.0f + 0.10f * grain + 0.22f * stain) * mix(0.86f, 1.1f, q.z) * mix(0.84f, 1.0f, angelo_ss(0.0f, 0.0010f, edge)));
        h = -0.00045f + 0.00014f * over + 0.00003f * grain + 0.00008f * angelo_ss(0.0f, 0.001f, edge);
      }
    }
  }
  const float4 bits = angelo_grains(make_float3(
      p.x * 150.0f + o.x + 0.8f * angelo_noise(make_float3(p.x * 90.0f, p.y * 90.0f, 2.5f)),
      p.y * 620.0f + o.y + 2.0f * angelo_noise(make_float3(p.x * 60.0f, p.y * 60.0f, 9.5f)), 0.5f));
  const float drift = angelo_ss(-0.15f, 0.55f, angelo_noise(make_float3(p.x * 23.0f + o.y, p.y * 34.0f, 5.5f)));
  const float bit = angelo_ss(0.02f, 0.25f, bits.x) * angelo_keep(0.0016f, a.px) * drift;
  c = mix(c, make_float3(0.13f, 0.075f, 0.042f), 0.55f * bit * angelo_ss(0.80f, 0.90f, bits.y));
  c = mix(c, make_float3(0.62f, 0.43f, 0.235f), 0.45f * bit * angelo_ss(0.60f, 0.80f, bits.z));
  AngeloSolidRaw out;
  if (flat_f < 0.5f) {
    const float line = angelo_noise(make_float3(p.x * 60.0f, p.y * 60.0f, p.z * 1900.0f));
    out.c = c * (0.72f + 0.34f * line); out.r = 0.9f; out.h = 0.00012f * line; return out;
  }
  if (a.face == 2u) {
    const float t = angelo_noise(make_float3(p.x * 130.0f, p.y * 300.0f, p.z * 700.0f));
    out.c = c * (1.05f + 0.2f * t); out.r = 0.95f; out.h = h + 0.0012f * t; return out;
  }
  out.c = c; out.r = 0.58f; out.h = h; return out;
}

ccl_device AngeloSolidRaw angelo_solid_drywall(const AngeloSolidAt a, const float3 p)
{
  const float deep = a.half_sz.z - fabsf(p.z);
  const float o = angelo_own(a.seed, 1) * 40.0f;
  AngeloSolidRaw out;
  if (fabsf(a.n.z) > 0.7f && a.face == 0u) {
    if (p.z > 0.0f) {
      const float peel = angelo_ss(-0.10f, 0.45f,
                                   angelo_noise(make_float3(p.x * 210.0f + o, p.y * 210.0f, 2.5f)) +
                                       0.45f * angelo_noise(make_float3(p.x * 470.0f, p.y * 470.0f + o, 5.5f)));
      AngeloSolidRaw w = angelo_solid_paint(a, p, 0.00010f * peel * angelo_keep(0.004f, a.px), false);
      w.r = 0.60f; return w;
    }
    const float f = angelo_noise(make_float3(p.x * 300.0f, p.y * 1400.0f + o, 4.5f)) + angelo_noise(make_float3(p.x * 900.0f + o, p.y * 700.0f, 8.5f));
    out.c = make_float3(0.33f, 0.27f, 0.205f) * (1.0f + 0.10f * f * angelo_keep(0.0012f, a.px));
    out.r = 0.93f; out.h = 0.000012f * f; return out;
  }
  const float4 b = angelo_grains(p * 640.0f + make_float3(o, 0.0f, 0.0f));
  const float hole = angelo_ss(0.42f, 0.72f, b.x) * fminf(b.y * 1.6f, 1.0f) * angelo_keep(0.0016f, a.px);
  const float crumb = angelo_fbm(p * 190.0f + make_float3(o, 0.0f, 0.0f));
  const float glass = angelo_ss(0.55f, 0.62f, angelo_noise(make_float3(p.x * 60.0f, p.y * 1300.0f, p.z * 1300.0f)));
  float3 c = make_float3(0.74f, 0.73f, 0.70f) * ((1.0f - 0.30f * hole) * (1.0f + 0.05f * crumb));
  c = mix(c, make_float3(0.80f, 0.80f, 0.80f), 0.3f * glass);
  const float h = -0.00025f * hole + ((a.face == 2u) ? (0.0013f * crumb) : 0.0f);
  const float paper = angelo_ss(0.00046f, 0.00038f, deep);
  const float3 pc = (p.z > 0.0f) ? make_float3(0.62f, 0.60f, 0.54f) : make_float3(0.33f, 0.27f, 0.205f);
  c = mix(c, pc * (0.92f + 0.15f * angelo_noise(p * 1500.0f)), paper);
  out.c = c; out.r = 0.95f; out.h = h + 0.0003f * paper; return out;
}

ccl_device AngeloSolidRaw angelo_solid_brick(const AngeloSolidAt a, const float3 p)
{
  const uint s = a.seed;
  const float3 q = p + make_float3(angelo_own(s, 1), angelo_own(s, 2), angelo_own(s, 3)) * 50.0f;
  float3 clay = a.tint * mix(1.28f, 0.72f, angelo_own(s, 4));
  clay = mix(clay, make_float3(0.060f, 0.030f, 0.028f), angelo_ss(0.82f, 1.0f, angelo_own(s, 5)) * 0.7f);
  clay *= mix(make_float3(0.88f, 0.82f, 1.05f), make_float3(1.20f, 1.48f, 1.30f), angelo_own(s, 8));
  const float cloud = angelo_fbm(q * 26.0f);
  const float4 speck = angelo_grains(q * 520.0f);
  const float4 big = angelo_grains(q * 330.0f + make_float3(angelo_noise(q * 700.0f), angelo_noise(q * 700.0f + make_float3(7.0f, 0.0f, 0.0f)), 0.0f) * 0.5f);
  const float ks = angelo_keep(0.0019f, a.px);
  float3 c = clay * (1.0f + 0.24f * cloud + 0.26f * (speck.y - 0.5f) * ks);
  c = mix(c, make_float3(0.045f, 0.026f, 0.024f), angelo_ss(0.95f, 0.97f, big.y) * angelo_ss(0.05f, 0.4f, big.x) * 0.6f);
  c = mix(c, make_float3(0.40f, 0.29f, 0.21f), angelo_ss(0.982f, 0.99f, big.z) * angelo_ss(0.08f, 0.4f, big.x) * 0.45f);
  float h = 0.00010f * (speck.x - 0.35f) * ks;
  float r = 0.90f;
  if (a.face == 0u) {
    const float drag = angelo_noise(make_float3(q.x * 190.0f, q.y * 60.0f, q.z * 60.0f)) * 0.6f + angelo_noise(make_float3(q.x * 60.0f, q.y * 260.0f, q.z * 260.0f));
    const float crease = angelo_ss(0.34f, 0.50f, angelo_noise(make_float3(q.x * 24.0f, q.y * 95.0f, q.z * 95.0f))) * angelo_ss(-0.1f, 0.4f, angelo_noise(q * 14.0f));
    const float flash = angelo_ss(0.05f, 0.75f, angelo_noise(make_float3(q.x * 11.0f, q.y * 17.0f, q.z * 17.0f)) + 0.5f * (angelo_own(s, 6) - 0.3f));
    c = mix(c, make_float3(0.085f, 0.040f, 0.036f) * (1.0f + 0.4f * cloud), 0.62f * flash);
    c *= (1.0f + 0.10f * drag) * (1.0f - 0.45f * crease);
    const float bloom = angelo_ss(0.012f, 0.0f, angelo_solid_edge_near(a, p) + 0.007f * cloud) * angelo_ss(0.1f, 0.5f, angelo_noise(q * 60.0f)) * angelo_own(s, 7);
    c = mix(c, make_float3(0.46f, 0.41f, 0.36f), 0.40f * bloom);
    const float dent = angelo_fbm(make_float3(q.x * 70.0f, q.y * 110.0f, q.z * 110.0f));
    c *= 1.0f + 0.10f * dent;
    h += 0.0004f * dent + 0.00016f * drag * angelo_keep(0.004f, a.px) - 0.0009f * crease + 0.0005f * cloud;
    r = 0.86f;
  }
  else if (a.face == 1u) { c *= 1.06f; }
  else {
    const float4 st = angelo_grains(q * 75.0f);
    c *= 1.22f * (0.88f + 0.24f * st.y);
    h += 0.0020f * cloud + 0.0030f * (st.y - 0.5f) * angelo_ss(0.0f, 0.25f, st.x) + 0.0005f * (big.x - 0.3f);
    r = 0.96f;
  }
  AngeloSolidRaw out; out.c = c; out.r = r; out.h = h; return out;
}

ccl_device AngeloSolidRaw angelo_solid_concrete(const AngeloSolidAt a, const float3 p)
{
  const float3 q = p + make_float3(angelo_own(a.seed, 1), angelo_own(a.seed, 2), angelo_own(a.seed, 3)) * 50.0f;
  const float cloud = angelo_fbm(q * 3.1f);
  const float blot = angelo_fbm(q * 19.0f);
  const float fine = angelo_fbm(q * 130.0f) * angelo_keep(0.005f, a.px);
  const float4 sand = angelo_grains(q * 700.0f);
  const float k = angelo_keep(0.0014f, a.px);
  float3 c = mix(make_float3(0.285f, 0.270f, 0.240f), make_float3(0.33f, 0.305f, 0.262f), angelo_own(a.seed, 4)) *
             (1.0f + 0.14f * cloud + 0.15f * blot + 0.13f * fine + 0.14f * (sand.y - 0.5f) * k);
  AngeloSolidRaw out;
  if (a.face == 0u) {
    float h = 0.00004f * (sand.x - 0.3f) * k + 0.00025f * cloud;
    if (a.n.z > 0.7f) {
      const float x = q.x + 0.004f * angelo_noise(make_float3(q.y * 3.0f, 1.5f, 0.5f));
      const float g = angelo_noise(make_float3(x * 330.0f, q.y * 2.6f, 2.5f)) + 0.7f * angelo_noise(make_float3(x * 720.0f, q.y * 5.0f, 6.5f));
      const float press = 0.55f + 0.45f * angelo_ss(-0.4f, 0.4f, angelo_noise(make_float3(x * 9.0f, q.y * 1.3f, 8.5f)));
      const float kg = angelo_keep(0.003f, a.px);
      h += 0.00034f * g * press * kg; c *= 1.0f + 0.11f * g * press * kg;
    }
    const float pit = angelo_ss(0.60f, 0.70f, angelo_noise(q * 260.0f)) * angelo_ss(0.0f, 0.3f, angelo_noise(q * 13.0f)) * angelo_keep(0.004f, a.px);
    out.c = c * (1.0f - 0.45f * pit); out.r = 0.88f; out.h = h - 0.0007f * pit; return out;
  }
  const float3 bend = make_float3(angelo_noise(q * 120.0f), angelo_noise(q * 120.0f + make_float3(31.0f, 0.0f, 0.0f)), angelo_noise(q * 120.0f + make_float3(0.0f, 57.0f, 0.0f)));
  const float4 st = angelo_grains(q * 82.0f + bend * 0.30f);
  const float least = mix(0.12f, 0.62f, st.w * st.w);
  const float stone = angelo_ss(least, least + 0.07f, st.x) * angelo_ss(0.30f, 0.32f, st.y);
  const float3 sc = mix(make_float3(0.17f, 0.165f, 0.155f), make_float3(0.36f, 0.30f, 0.23f), st.z) * (0.9f + 0.35f * (st.w - 0.5f) + 0.12f * blot);
  c = mix(c, sc, stone);
  if (a.face == 1u) { out.c = c; out.r = mix(0.8f, 0.5f, stone); out.h = -0.00005f * (1.0f - stone); return out; }
  const float dir = (st.z > 0.5f) ? 1.0f : -1.0f;
  out.c = c * 1.08f; out.r = 0.95f; out.h = 0.0022f * blot + 0.0032f * dir * stone * angelo_ss(least, least + 0.4f, st.x); return out;
}

ccl_device float angelo_solid_rust(const AngeloSolidAt a, const float3 p)
{
  const float3 q = p + make_float3(angelo_own(a.seed, 1), angelo_own(a.seed, 2), 0.0f) * 50.0f;
  const float edge = angelo_ss(0.010f, 0.0f, angelo_solid_edge_near(a, p));
  return angelo_ss(0.34f, 0.72f, angelo_fbm(q * 15.0f) + 0.35f * angelo_noise(q * 160.0f) + 0.30f * edge + 0.5f * (angelo_own(a.seed, 3) - 0.5f));
}

ccl_device AngeloSolidRaw angelo_solid_metal(const AngeloSolidAt a, const float3 p)
{
  const float o = angelo_own(a.seed, 1) * 50.0f;
  const float cloud = angelo_fbm(make_float3(p.x * 7.0f + o, p.y * 7.0f, p.z * 7.0f));
  AngeloSolidRaw out;
  if (a.face != 0u) {
    const float3 c = (a.matter == 21u) ? make_float3(0.86f, 0.87f, 0.88f) : make_float3(0.53f, 0.52f, 0.50f);
    if (a.face == 1u) {
      const float d = p.x + p.y + p.z;
      const float s = angelo_noise(make_float3(d * 900.0f, 1.5f, o)) + 0.5f * angelo_noise(make_float3(d * 2300.0f, 4.5f, o));
      out.c = c * (0.96f + 0.04f * s); out.r = 0.34f; out.h = 0.000016f * s * angelo_keep(0.0011f, a.px); return out;
    }
    const float4 g = angelo_grains((p + make_float3(o, 0.0f, 0.0f)) * 900.0f);
    out.c = c * (0.55f + 0.3f * g.y); out.r = 0.68f;
    out.h = (0.00035f * angelo_ss(0.0f, 0.5f, g.x) + 0.0003f * (g.z - 0.5f)) * angelo_keep(0.0011f, a.px) + 0.0012f * cloud;
    return out;
  }
  if (a.matter == 19u) {
    const float k = angelo_keep(0.0006f, a.px);
    const float s = angelo_noise(make_float3(p.x * 7.0f + o, p.y * 3600.0f, p.z * 3600.0f)) +
                    0.8f * angelo_noise(make_float3(p.x * 23.0f, p.y * 7300.0f + o, p.z * 7300.0f)) * angelo_keep(0.0004f, a.px);
    const float broad = angelo_noise(make_float3(p.x * 2.5f, p.y * 420.0f + o, p.z * 420.0f));
    out.c = make_float3(0.555f, 0.545f, 0.525f) * (1.0f + 0.045f * s * k + 0.025f * broad); out.r = 0.29f + 0.03f * cloud; out.h = 0.000005f * s * k; return out;
  }
  if (a.matter == 20u) { out.c = make_float3(0.55f, 0.556f, 0.554f); out.r = 0.045f + 0.02f * angelo_ss(0.1f, 0.9f, cloud); out.h = 0.0f; return out; }
  if (a.matter == 21u) {
    const float s = angelo_noise(make_float3(p.x * 0.8f + o, p.y * 900.0f, p.z * 900.0f));
    out.c = make_float3(0.84f, 0.85f, 0.86f) * (1.0f + 0.02f * s + 0.02f * cloud); out.r = 0.36f + 0.04f * cloud; out.h = 0.000006f * s * angelo_keep(0.0014f, a.px); return out;
  }
  const float r = angelo_solid_rust(a, p);
  const float grit = angelo_fbm(p * 620.0f + make_float3(o, 0.0f, 0.0f)) * angelo_keep(0.0016f, a.px);
  const float flake = angelo_noise(p * 75.0f + make_float3(0.0f, o, 0.0f));
  const float3 scale_c = make_float3(0.150f, 0.155f, 0.170f) * (1.0f + 0.22f * cloud + 0.10f * flake);
  const float3 red = mix(make_float3(0.205f, 0.075f, 0.028f), make_float3(0.095f, 0.036f, 0.020f), angelo_ss(-0.4f, 0.5f, flake)) * (1.0f + 0.30f * grit);
  out.c = mix(scale_c, red, r); out.r = mix(0.46f + 0.06f * cloud, 0.95f, r); out.h = r * (0.00008f + 0.00009f * grit) + 0.00002f * flake; return out;
}

ccl_device AngeloSolidRaw angelo_solid_brushed(const AngeloSolidAt a, const float3 p)
{
  const uint s = a.seed;
  const float3 q = p + make_float3(angelo_own(s, 31), angelo_own(s, 32), angelo_own(s, 33)) * 40.0f;
  const AngeloSolidRaw wood = angelo_solid_wood(angelo_solid_pine(), s, a.half_sz.z, a.px, p);
  const float across = q.y + q.z + 0.0025f * angelo_noise(make_float3(q.x * 6.0f, 1.5f, q.z * 3.0f));
  const float lane = across / 0.043f + 0.25f * angelo_noise(make_float3(q.x * 2.3f, 5.5f, 0.5f));
  const float id = floorf(lane);
  const float side = fabsf(lane - id - 0.5f);
  const float full = angelo_ss(-0.5f, 0.5f, angelo_noise(make_float3(q.x * 3.4f + id * 7.3f, id * 1.7f, 2.5f)));
  const float bristle = angelo_noise(make_float3(q.x * 6.0f + id * 3.1f, across * 780.0f, 0.5f)) * angelo_keep(0.0013f, a.px) +
                        0.7f * angelo_noise(make_float3(q.x * 2.5f + id * 5.7f, across * 330.0f, 4.5f)) * angelo_keep(0.003f, a.px);
  const float lap = angelo_ss(0.44f, 0.5f, side) * angelo_keep(0.004f, a.px);
  float h = 0.000045f * bristle * (0.45f + 0.75f * full) + 0.000022f * lap + 0.4f * wood.h;
  const float cloud = 0.5f * angelo_fbm(q * 3.0f);
  float3 c = a.tint * (1.0f + 0.03f * cloud + 0.018f * bristle);
  float r = 0.36f + 0.05f * cloud + 0.04f * (1.0f - full);
  if (a.wear > 0.0f) {
    const float e = angelo_solid_edge_near(a, p);
    const float rag = angelo_fbm(q * 70.0f);
    const float film = a.wear * angelo_ss(0.035f, 0.0f, e) * (0.55f + 0.45f * cloud);
    c *= mix(make_float3(1.0f, 1.0f, 1.0f), make_float3(0.80f, 0.735f, 0.63f), film);
    float gone = e - a.wear * (0.0016f + 0.012f * angelo_ss(-0.35f, 1.0f, rag) * angelo_ss(-0.45f, 0.6f, angelo_noise(q * 9.0f)));
    const float3 bend = make_float3(angelo_noise(q * 160.0f), angelo_noise(q * 160.0f + make_float3(31.0f, 0.0f, 0.0f)), 0.0f);
    const float4 g = angelo_grains(q * 62.0f + bend * 0.35f);
    const float kept = (g.y > 1.0f - 0.20f * a.wear * mix(1.0f, 0.18f, angelo_ss(0.004f, 0.030f, e))) ? 0.0f : 1.0f;
    gone = fminf(gone, (0.55f - 0.40f * g.z - g.x) * 0.016f + kept);
    const float primer = angelo_ss(0.0009f, 0.0005f, gone);
    const float bare = angelo_ss(0.0002f, -0.0002f, gone);
    c = mix(c, make_float3(0.60f, 0.585f, 0.54f) * (1.0f + 0.08f * rag), primer);
    c = mix(c, wood.c * make_float3(0.66f, 0.57f, 0.46f), bare);
    h += -0.00007f * primer - 0.00010f * bare + 0.6f * wood.h * bare;
    r = mix(mix(r + 0.10f * a.wear, 0.70f, primer), 0.66f, bare);
  }
  AngeloSolidRaw out; out.c = c; out.r = r; out.h = h; return out;
}

ccl_device AngeloSolidRaw angelo_solid_scuffed(const AngeloSolidAt a, const float3 p, AngeloSolidRaw w)
{
  if (a.wear > 0.0f) {
    const float3 q = p + make_float3(angelo_own(a.seed, 34) * 40.0f, 0.0f, 0.0f);
    const float rub = a.wear * angelo_ss(-0.35f, 0.55f, angelo_fbm(make_float3(q.x * 3.0f, q.y * 8.0f, q.z * 8.0f)));
    w.c = mix(w.c, make_float3(0.40f, 0.31f, 0.215f), 0.16f * rub);
    w.c *= 1.0f - 0.35f * a.wear * angelo_ss(0.0025f, 0.0f, angelo_solid_edge_near(a, p));
    w.r = mix(w.r, 0.64f, rub);
  }
  return w;
}

ccl_device AngeloSolidRaw angelo_solid_floorboard(const AngeloSolidAt a, const float3 p)
{
  const uint s = a.seed;
  AngeloWoodSpec kind = angelo_solid_pine();
  kind.ring = mix(0.0015f, 0.0042f, angelo_own(s, 60));
  kind.knots = mix(0.3f, 2.6f, angelo_own(s, 61) * angelo_own(s, 61));
  const AngeloSolidRaw w = angelo_solid_wood(kind, s, a.half_sz.z, a.px, p);
  if (a.face != 0u) { return angelo_solid_worked(a, p, w); }
  const float3 q = p + make_float3(angelo_own(s, 62), angelo_own(s, 63), 0.0f) * 40.0f;
  const float3 aged = a.tint * mix(0.70f, 1.30f, angelo_own(s, 65)) * mix(make_float3(1.10f, 1.0f, 0.84f), make_float3(0.93f, 1.0f, 1.12f), angelo_own(s, 64));
  float3 c = angelo_pow3(w.c, make_float3(1.12f, 1.12f, 1.12f)) * aged;
  c = mix(c, make_float3(1.12f, 1.0f, 0.82f) * dot(c, make_float3(0.30f, 0.60f, 0.10f)), 0.42f * angelo_own(s, 66) * angelo_own(s, 66));
  const float water = angelo_ss(0.58f, 0.86f, angelo_fbm(make_float3(q.x * 5.0f, q.y * 17.0f, 1.5f)) + 0.12f * angelo_noise(make_float3(q.x * 60.0f, q.y * 300.0f, 1.5f)) + 0.5f * (angelo_own(s, 67) - 0.62f));
  c = mix(c, make_float3(0.055f, 0.043f, 0.032f), 0.60f * water);
  const float rub = angelo_ss(-0.25f, 0.75f, angelo_fbm(make_float3(q.x * 2.4f, q.y * 9.0f, 4.5f)) + 1.1f * a.wear - 0.25f);
  c = mix(c, mix(c, make_float3(0.36f, 0.27f, 0.185f), 0.35f) * 1.04f, rub);
  float r = mix(0.36f, 0.68f, rub);
  float h = w.h + 0.00003f * angelo_noise(make_float3(q.x * 30.0f, q.y * 160.0f, 0.5f)) * angelo_keep(0.006f, a.px);
  const float s1 = angelo_ss(0.030f, 0.0f, fabsf(angelo_noise(make_float3(q.x * 5.0f + q.y * 40.0f, q.y * 330.0f, 2.5f)))) * angelo_ss(0.10f, 0.45f, angelo_noise(make_float3(q.x * 9.0f, q.y * 30.0f, 6.5f)));
  const float s2 = angelo_ss(0.030f, 0.0f, fabsf(angelo_noise(make_float3((q.x + 1.7f * q.y) * 260.0f, (q.y - 0.6f * q.x) * 6.0f, 8.5f)))) * angelo_ss(0.28f, 0.55f, angelo_noise(make_float3(q.x * 11.0f, q.y * 11.0f, 3.5f)));
  const float scratch = fmaxf(s1, s2) * angelo_keep(0.0008f, a.px);
  c = mix(c, c * 1.35f + make_float3(0.05f, 0.04f, 0.028f), 0.70f * scratch * (1.0f - water));
  h -= 0.00004f * scratch;
  const float dent = angelo_ss(0.62f, 0.95f, angelo_noise(make_float3(q.x * 55.0f, q.y * 75.0f, 7.5f)));
  h -= 0.00045f * dent; c *= 1.0f - 0.12f * dent;
  const float split = angelo_ss(0.020f, 0.004f, fabsf(angelo_noise(make_float3(q.x * 1.9f, q.y * 62.0f, 5.5f)))) * angelo_ss(0.35f, 0.60f, angelo_noise(make_float3(q.x * 3.1f, q.y * 14.0f, 9.5f))) * angelo_keep(0.0016f, a.px);
  c = mix(c, make_float3(0.020f, 0.015f, 0.011f), 0.85f * split); h -= 0.0006f * split;
  const float u = p.x + a.half_sz.x - 0.020f;
  const float joist = floorf(u / 0.4064f + 0.5f);
  const float3 j = angelo_three(angelo_hash(int(joist), (p.y < 0.0f) ? -1 : 1, int(s)));
  const float dx = u - joist * 0.4064f - (j.x - 0.5f) * 0.010f;
  const float dy = fabsf(p.y) - fmaxf(a.half_sz.y - 0.020f, 0.0f) - (j.y - 0.5f) * 0.008f;
  const float bleed = expf(-(dx * dx * 0.05f + dy * dy) / (0.0042f * 0.0042f));
  const float nail = angelo_ss(0.0026f, 0.0021f, fmaxf(fabsf(dx), fabsf(dy) * 1.6f));
  c *= 1.0f - 0.62f * bleed; c = mix(c, make_float3(0.060f, 0.045f, 0.036f), nail); h -= 0.0005f * nail; r = mix(r, 0.6f, nail);
  const float e = angelo_solid_edge_near(a, p) + 0.0012f * angelo_noise(make_float3(q.x * 35.0f, q.y * 35.0f, 2.5f));
  const float round_f = angelo_ss(0.005f, 0.0f, e);
  h -= 0.0011f * round_f * round_f;
  const float cup = p.y / fmaxf(a.half_sz.y, 1e-4f);
  h += 0.0005f * (angelo_own(s, 68) - 0.25f) * cup * cup;
  c = mix(c, make_float3(0.028f, 0.021f, 0.015f), 0.80f * angelo_ss(0.0026f, 0.0f, e));
  r = mix(r, 0.85f, angelo_ss(0.003f, 0.0f, e));
  AngeloSolidRaw out; out.c = c; out.r = r; out.h = h; return out;
}

ccl_device AngeloSolidRaw angelo_solid_stone_mineral(const AngeloSolidAt a, const float3 p)
{
  AngeloSolidRaw out;
  if (a.matter == 8u) {
    const float3 q = p + make_float3(angelo_own(a.seed, 1) * 50.0f, angelo_own(a.seed, 2) * 50.0f, 0.0f);
    const float4 sand = angelo_grains(q * 1150.0f); const float cloud = angelo_fbm(q * 45.0f); const float k = angelo_keep(0.0012f, a.px);
    float3 c = mix(make_float3(0.235f, 0.220f, 0.195f), make_float3(0.31f, 0.285f, 0.24f), angelo_own(a.seed, 3)) * (1.0f + 0.13f * cloud);
    const float3 g = mix(make_float3(0.40f, 0.33f, 0.24f), make_float3(0.10f, 0.085f, 0.07f), angelo_ss(0.72f, 0.80f, sand.y));
    c = mix(c, g, 0.30f * angelo_ss(0.05f, 0.35f, sand.x) * angelo_ss(0.35f, 0.60f, sand.z) * k);
    out.c = c; out.r = 0.95f; out.h = 0.00014f * (sand.x - 0.3f) * k + ((a.face == 2u) ? 0.0016f : 0.0003f) * cloud; return out;
  }
  if (a.matter == 16u) {
    const float3 q = p + angelo_solid_o3(a.seed);
    const float3 bend = make_float3(angelo_noise(q * 230.0f), angelo_noise(q * 230.0f + make_float3(31.0f, 0.0f, 0.0f)), angelo_noise(q * 230.0f + make_float3(0.0f, 57.0f, 0.0f)));
    const float4 big = angelo_grains(q * 175.0f + bend * 0.55f); const float4 sml = angelo_grains(q * 430.0f + bend * 0.7f);
    const float kb = angelo_keep(0.0055f, a.px); const float ks = angelo_keep(0.0023f, a.px);
    const float zone = angelo_noise(q * 90.0f);
    const float cleave = angelo_noise(make_float3(q.x * 900.0f + big.z * 30.0f, (q.y + q.z) * 160.0f, big.w * 9.0f)) * angelo_keep(0.0014f, a.px);
    const float3 cream = make_float3(0.60f, 0.53f, 0.46f); const float3 grey = make_float3(0.235f, 0.225f, 0.215f);
    const float3 feld = mix(a.tint, cream, 0.65f * big.z + 0.12f * zone) * (0.88f + 0.14f * zone + 0.16f * (sml.z - 0.5f) * ks + 0.07f * cleave);
    float3 c = mix(feld, grey * (0.80f + 0.4f * big.w + 0.12f * cleave), angelo_ss(0.68f, 0.76f, big.y) * angelo_ss(0.0f, 0.05f, big.x));
    const float chain = angelo_noise(q * 62.0f) + 0.35f * angelo_ss(0.22f, 0.0f, big.x);
    const float mica = angelo_ss(0.80f, 0.86f, sml.y + 0.40f * chain) * angelo_ss(0.0f, 0.10f, sml.x);
    c = mix(c, make_float3(0.026f, 0.025f, 0.026f) * (0.6f + 1.2f * sml.w), mica * 0.94f);
    const float3 far_c = mix(mix(mix(a.tint, cream, 0.325f), grey, 0.25f), make_float3(0.031f, 0.030f, 0.031f), 0.20f);
    c = mix(far_c * 0.92f, c, kb);
    if (a.face == 0u) { out.c = c; out.r = mix(0.07f, 0.20f, mica); out.h = -0.000003f * mica * ks; return out; }
    if (a.face == 1u) { out.c = mix(c * 0.9f, make_float3(0.36f, 0.34f, 0.32f), 0.22f); out.r = 0.62f; out.h = 0.00002f * angelo_noise(make_float3(q.x * 700.0f, 3.5f, 0.5f)); return out; }
    const float st = (big.y - 0.5f) * angelo_ss(0.0f, 0.25f, big.x) * 0.0024f + (sml.z - 0.5f) * angelo_ss(0.0f, 0.25f, sml.x) * 0.0009f;
    out.c = mix(c, make_float3(0.42f, 0.39f, 0.36f), 0.24f); out.r = 0.85f; out.h = st + 0.0018f * angelo_fbm(q * 32.0f); return out;
  }
  if (a.matter == 17u) {
    const float3 q = p + angelo_solid_o3(a.seed); const float4 g = angelo_grains(q * 640.0f); const float k = angelo_keep(0.0016f, a.px);
    const float inside = angelo_ss(0.02f, 0.30f, g.x);
    float3 c = a.tint * (1.0f + 0.035f * angelo_fbm(q * 14.0f) + 0.10f * (g.y - 0.5f) * k);
    c = mix(c, a.tint * 0.42f, angelo_ss(0.955f, 0.965f, g.z) * inside * k * 0.75f);
    c = mix(c, a.tint * 0.70f, angelo_ss(0.90f, 0.92f, g.w) * inside * k * 0.6f);
    const float vein = angelo_ss(0.030f, 0.0f, fabsf(angelo_noise(q * 3.1f) + 0.30f * angelo_noise(q * 17.0f)));
    c = mix(c * mix(0.975f, 1.0f, k), a.tint * 0.62f, 0.22f * vein);
    if (a.face == 0u) { out.c = c; out.r = 0.10f; out.h = 0.0f; return out; }
    if (a.face == 1u) { out.c = c * 0.96f; out.r = 0.6f; out.h = 0.00002f * angelo_noise(make_float3(q.x * 700.0f, 3.5f, 0.5f)); return out; }
    out.c = c; out.r = 0.72f; out.h = 0.0016f * angelo_fbm(q * 40.0f) + 0.0005f * (g.y - 0.5f) * inside * k; return out;
  }
  if (a.matter == 18u) {
    const float3 q = p + make_float3(angelo_own(a.seed, 1) * 50.0f, 0.0f, 0.0f);
    if (a.face == 0u) { const float w = angelo_fbm(q * 11.0f); out.c = a.tint * (1.0f + 0.008f * w); out.r = 0.055f + 0.01f * fabsf(w); out.h = 0.00005f * w; return out; }
    const float3 e = a.half_sz - angelo_abs3(p);
    const float glaze = angelo_ss(0.0010f, 0.0008f, fminf(e.z, fminf(e.y, e.x)));
    const float shell = angelo_noise(q * 46.0f);
    const float sugar = angelo_fbm(q * 900.0f) * angelo_keep(0.0011f, a.px);
    const float h = (a.face == 2u) ? (0.0022f * shell + 0.00014f * sinf(shell * 34.0f)) : 0.0f;
    out.c = mix(make_float3(0.70f, 0.68f, 0.635f), a.tint, glaze) * (1.0f + 0.04f * sugar);
    out.r = mix(0.52f, 0.06f, glaze); out.h = (h + 0.00003f * sugar) * (1.0f - 0.7f * glaze); return out;
  }
  const uint s = a.seed; const float3 q = p + angelo_solid_o3(s);
  const float3 base = a.tint * mix(0.72f, 1.28f, angelo_own(s, 5)) * mix(make_float3(1.18f, 1.0f, 0.78f), make_float3(0.90f, 1.0f, 1.12f), angelo_own(s, 4));
  const float lift = q.y + 0.006f * angelo_noise(q * 14.0f) + 0.10f * (angelo_own(s, 6) - 0.5f) * q.x;
  const float bed = angelo_noise(make_float3(q.x * 4.0f, lift * 95.0f, q.z * 4.0f)) + 0.5f * angelo_noise(make_float3(q.x * 9.0f, lift * 260.0f, q.z * 9.0f));
  const float cloud = angelo_fbm(q * 21.0f); const float4 sand = angelo_grains(q * 1050.0f); const float ks = angelo_keep(0.0010f, a.px);
  float3 c = base * (1.0f + 0.17f * bed + 0.20f * cloud + 0.34f * (sand.y - 0.5f) * ks);
  c = mix(c, make_float3(0.30f, 0.155f, 0.062f), 0.34f * angelo_ss(0.25f, 0.95f, cloud + 0.5f * bed));
  if (a.face == 1u) { out.c = c * 1.05f; out.r = 0.80f; out.h = 0.00003f * angelo_noise(make_float3(q.x * 600.0f, 2.5f, 0.5f)); return out; }
  const float4 chip = angelo_grains(make_float3(q.x * 38.0f, lift * 80.0f, q.z * 38.0f) + make_float3(cloud, bed, 0.0f) * 0.35f);
  const float h = 0.0042f * cloud + 0.0011f * bed + 0.0042f * (chip.y - 0.5f) * angelo_ss(0.0f, 0.22f, chip.x) +
                  0.00016f * (sand.x - 0.3f) * ks + 0.00025f * angelo_fbm(q * 260.0f) * angelo_keep(0.003f, a.px);
  if (a.face == 0u) { c *= 1.0f - 0.22f * angelo_ss(0.0f, -0.0045f, h); }
  out.c = c; out.r = 0.93f; out.h = h; return out;
}

ccl_device AngeloSolidRaw angelo_solid_fittings(const AngeloSolidAt a, const float3 p)
{
  AngeloSolidRaw out;
  if (a.matter == 4u) {
    if (a.face != 0u || a.n.z < 0.5f) {
      const float l = angelo_noise(make_float3(p.x * 50.0f, p.y * 50.0f, p.z * 2600.0f));
      const float f = angelo_fbm(p * 230.0f);
      out.c = make_float3(0.30f, 0.29f, 0.265f) * (1.0f + 0.10f * l + 0.10f * f); out.r = 0.94f;
      out.h = (a.face == 2u) ? (0.0008f * f + 0.0004f * l) : 0.0f; return out;
    }
    AngeloWoodSpec plate = angelo_solid_oak();
    plate.ring = 0.0075f; plate.band = 0.8f; plate.fall = 0.35f; plate.pores = 0.0f; plate.rays = 0.0f; plate.knots = 0.5f;
    const float line = angelo_noise(make_float3(p.x * 11.0f, p.y * 420.0f, 4.5f));
    const float g = (angelo_solid_wood(plate, a.seed % 7u + 3u, 0.004f, a.px, make_float3(p.x * 0.9f, p.y * 0.45f, 0.0f)).h / 0.00002f - 0.4f) * 0.00022f + 0.00007f * line * angelo_keep(0.0024f, a.px);
    AngeloSolidRaw w = angelo_solid_paint(a, p, g, true);
    const float run = angelo_fbm(make_float3(p.x * 22.0f, p.y * 3.0f, angelo_own(a.seed, 41) * 30.0f));
    w.c = mix(w.c, make_float3(0.20f, 0.185f, 0.155f), fminf(0.07f * angelo_ss(0.00006f, -0.00006f, g) + 0.05f * angelo_ss(0.0f, 0.8f, run), 0.2f));
    w.r = 0.58f; return w;
  }
  if (a.matter == 10u) {
    const float o = angelo_own(a.seed, 1) * 50.0f; const float deep = a.half_sz.z - p.z;
    if (((a.n.z < 0.5f || a.face != 0u) && deep > 0.0011f) || a.n.z < -0.5f) {
      const float g = angelo_ss(0.35f, 0.5f, angelo_noise(make_float3(p.x * 90.0f + o, p.y * 1700.0f, p.z * 1700.0f)));
      const float b = angelo_fbm((p + make_float3(o, 0.0f, 0.0f)) * 160.0f);
      out.c = mix(make_float3(0.016f, 0.015f, 0.014f) * (1.0f + 0.3f * b), make_float3(0.12f, 0.115f, 0.105f), 0.35f * g); out.r = 0.62f; out.h = 0.0004f * b; return out;
    }
    const float3 q = make_float3(p.x * 690.0f + o, p.y * 690.0f, 0.5f);
    const float4 g = angelo_grains(q); const float k = angelo_keep(0.0014f, a.px); const float3 t = a.tint;
    const float blend = angelo_ss(-0.45f, 0.45f, angelo_noise(make_float3(p.x * 7.0f + o, p.y * 5.0f, 3.5f)) + 1.3f * (angelo_own(a.seed, 2) - 0.5f));
    const float3 warm = t * make_float3(1.75f, 1.45f, 1.12f); const float3 pale = t * 2.1f + make_float3(0.03f, 0.03f, 0.03f); const float3 dark = t * 0.34f;
    const float w1 = mix(0.16f, 0.44f, blend); const float w2 = mix(0.10f, 0.22f, 1.0f - blend) * 0.6f;
    float3 c = mix(t, warm, angelo_ss(1.0f - w1 - 0.01f, 1.0f - w1 + 0.01f, g.y));
    c = mix(c, pale, angelo_ss(1.0f - w2 - 0.01f, 1.0f - w2 + 0.01f, g.y));
    c = mix(dark, c, angelo_ss(0.29f, 0.31f, g.y)) * (0.75f + 0.5f * g.z);
    c = mix(mix(mix(mix(t, warm, w1), pale, w2), dark, 0.30f), c, k) * (1.0f - mix(0.10f, 0.72f * angelo_ss(0.10f, 0.0f, g.x), k));
    const float3 f = q - angelo_floor3(q) - make_float3(0.5f, 0.5f, 0.5f);
    const float h = k * (0.00055f * angelo_ss(0.0f, 0.45f, g.x) + 0.00022f * ((g.z - 0.5f) * f.x + (g.w - 0.5f) * f.y));
    const float worn = angelo_ss(0.42f, 0.7f, angelo_noise(make_float3(p.x * 40.0f, p.y * 40.0f + o, 9.5f)));
    out.c = mix(c, make_float3(0.030f, 0.028f, 0.026f), 0.35f * worn); out.r = 0.93f; out.h = h; return out;
  }
  if (a.matter == 11u) {
    const float o = angelo_own(a.seed, 1) * 50.0f; const float skin = a.half_sz.z - p.z;
    if ((a.n.z > 0.5f || skin < 0.0007f) && a.face == 0u) {
      const float w = angelo_fbm(make_float3(p.x * 28.0f + o, p.y * 28.0f, 1.5f));
      const float thin = angelo_ss(0.0018f, 0.0f, fminf(a.half_sz.x - fabsf(p.x), a.half_sz.y - fabsf(p.y)));
      const float3 c = a.tint * ((1.0f + 0.018f * w) * mix(1.0f, 0.90f, thin) * (1.0f + 0.05f * (angelo_own(a.seed, 2) - 0.5f)));
      const float pin = angelo_ss(0.80f, 0.86f, angelo_noise(make_float3(p.x * 900.0f, p.y * 900.0f + o, 6.5f)));
      out.c = c * (1.0f - 0.25f * pin); out.r = 0.09f + 0.02f * fabsf(w); out.h = 0.000035f * w - 0.0009f * thin * thin; return out;
    }
    const float4 g = angelo_grains((p + make_float3(o, 0.0f, 0.0f)) * 1500.0f);
    const float b = angelo_fbm((p + make_float3(o, 0.0f, 0.0f)) * 150.0f);
    const float glass = angelo_ss(0.00075f, 0.00060f, skin);
    out.c = mix(make_float3(0.55f, 0.40f, 0.29f) * (1.0f + 0.10f * b + 0.14f * (g.y - 0.5f) * angelo_keep(0.0007f, a.px)), a.tint, glass);
    out.r = mix(0.93f, 0.15f, glass); out.h = ((a.face == 2u) ? (0.0009f * b) : 0.0f) * (1.0f - glass); return out;
  }
  if (a.matter == 12u) {
    const float o = angelo_own(a.seed, 1) * 50.0f;
    if (a.n.z > 0.7f && a.face == 0u) {
      const float f = angelo_noise(make_float3(p.x * 1300.0f + o, p.y * 260.0f, 1.5f)) + angelo_noise(make_float3(p.x * 420.0f, p.y * 900.0f + o, 4.5f));
      const float fold = angelo_fbm(make_float3(p.x * 14.0f + o, p.y * 14.0f, 2.5f));
      out.c = make_float3(0.33f, 0.205f, 0.105f) * (1.0f + 0.09f * f + 0.10f * fold); out.r = 0.80f; out.h = 0.0012f * fold + 0.00002f * f; return out;
    }
    const float3 q = p + make_float3(o, 0.0f, 0.0f);
    const float3 curl = make_float3(angelo_noise(q * 70.0f), angelo_noise(q * 70.0f + make_float3(31.0f, 0.0f, 0.0f)), angelo_noise(q * 70.0f + make_float3(0.0f, 57.0f, 0.0f)));
    const float3 w = q + curl * 0.006f;
    const float clump = angelo_fbm(make_float3(w.x * 36.0f, w.y * 36.0f, w.z * 90.0f));
    const float t1 = 1.0f - fminf(fabsf(angelo_noise(make_float3(w.x * 420.0f, w.y * 420.0f, w.z * 700.0f)) * 4.0f), 1.0f);
    const float t2 = 1.0f - fminf(fabsf(angelo_noise(make_float3(w.x * 1100.0f, w.y * 1100.0f, w.z * 1500.0f)) * 4.0f), 1.0f);
    const float fiber_thread = 0.6f * t1 * angelo_keep(0.0016f, a.px) + 0.5f * t2 * angelo_keep(0.0007f, a.px);
    const float lit = clamp(0.74f + 0.34f * clump + 0.30f * fiber_thread, 0.25f, 1.25f);
    const float3 c = a.tint * angelo_pow3(make_float3(lit, lit, lit), make_float3(0.55f, 1.35f, 1.2f));
    out.c = mix(c, make_float3(0.86f, 0.72f, 0.72f), 0.28f * fiber_thread); out.r = 1.0f; out.h = 0.0035f * clump + 0.0006f * fiber_thread; return out;
  }
  if (a.matter == 13u) {
    const float o = angelo_own(a.seed, 1) * 50.0f; const float up = p.z + a.half_sz.z;
    if (up < 0.0018f) {
      const float w = angelo_noise(make_float3(p.x * 900.0f + o, p.y * 160.0f, 1.5f)) + angelo_noise(make_float3(p.x * 160.0f, p.y * 900.0f + o, 4.5f));
      out.c = make_float3(0.34f, 0.27f, 0.175f) * (1.0f + 0.16f * w); out.r = 0.95f; out.h = 0.0001f * w; return out;
    }
    const float2 sway = make_float2(angelo_noise(make_float3(p.x * 9.0f + o, p.y * 9.0f, 2.5f)), angelo_noise(make_float3(p.x * 9.0f, p.y * 9.0f + o, 7.5f)));
    const float lean = 0.35f * (up - 0.0018f); const float kf = angelo_keep(0.0009f, a.px);
    const float2 fuzz = make_float2(angelo_noise(make_float3(p.x * 1300.0f, p.y * 1300.0f + o, p.z * 300.0f)), angelo_noise(make_float3(p.x * 1300.0f + o, p.y * 1300.0f, p.z * 300.0f + 7.5f))) * kf;
    const float4 g = angelo_grains(make_float3((p.x + sway.x * lean) * 330.0f + o + 0.30f * fuzz.x, (p.y + sway.y * lean) * 330.0f + 0.30f * fuzz.y, 0.5f));
    const float k = angelo_keep(0.0042f, a.px); const float dome = angelo_ss(-0.12f, 0.62f, g.x);
    const float sn = sinf(g.z * 6.2831853f); const float cs = cosf(g.z * 6.2831853f);
    const float u = p.x * cs + p.y * sn; const float v = p.y * cs - p.x * sn;
    const float twist = angelo_noise(make_float3(u * 420.0f + g.w * 40.0f, v * 2600.0f + p.z * 500.0f, g.y * 9.0f)) * kf;
    const float shade = mix(0.61f, mix(0.34f, 1.0f, dome) * (0.84f + 0.32f * g.y) * (1.0f + 0.42f * twist), k);
    const float brushed = 1.0f + 0.10f * angelo_ss(-0.3f, 0.3f, sway.x + 0.4f * angelo_noise(make_float3(p.x * 31.0f, p.y * 31.0f + o, 3.5f))) - 0.05f;
    const float warm = 1.0f + 0.10f * (g.w - 0.5f) * k;
    out.c = a.tint * shade * brushed * make_float3(warm, 1.0f, 1.0f / warm); out.r = 1.0f;
    out.h = (a.n.z > 0.5f) ? (0.0012f * dome * k + 0.00016f * twist) : (0.0004f * dome * k); return out;
  }
  if (a.matter == 14u) {
    const float o = angelo_own(a.seed, 1) * 50.0f; const float t = 0.00062f;
    const float x = p.x + 0.00035f * angelo_noise(make_float3(p.y * 60.0f, p.x * 130.0f + o, 1.5f));
    const float y = p.y + 0.00035f * angelo_noise(make_float3(p.x * 60.0f + o, p.y * 130.0f, 6.5f));
    const int i = int(floorf(x / t)); const int j = int(floorf(y / t));
    const float u = x / t - floorf(x / t) - 0.5f; const float v = y / t - floorf(y / t) - 0.5f;
    const bool over = ((i + j) & 1) == 0; const int s = int(a.seed);
    const float warp = angelo_unit(angelo_hash(i, s, 61)); const float weft = angelo_unit(angelo_hash(j, s, 67));
    const float fat_i = 0.40f + 0.09f * angelo_noise(make_float3(warp * 50.0f, p.y * 45.0f, 2.5f));
    const float fat_j = 0.40f + 0.09f * angelo_noise(make_float3(weft * 50.0f, p.x * 45.0f, 8.5f));
    const float across = over ? u : v; const float along = over ? v : u; const float fat = over ? fat_i : fat_j; const float yarn = over ? warp : weft;
    const float round_f = 1.0f - (across / fat) * (across / fat);
    const float hole = angelo_ss(-0.05f, 0.10f, round_f);
    const float up = sqrtf(fmaxf(round_f, 0.0f)) * (1.0f - 1.6f * along * along);
    const float fibre = angelo_noise(make_float3(across * 9.0f + yarn * 70.0f, along * 1.5f + float(i + 3 * j) * 1.7f, 0.5f));
    const float k = angelo_keep(0.0013f, a.px);
    const float fine = mix(0.30f, 1.0f, hole) * mix(0.80f, 1.06f, fmaxf(up, 0.0f)) * (1.0f + 0.10f * fibre * hole);
    const float bands = 1.0f + 0.13f * ((warp - 0.5f) + (weft - 0.5f)) * angelo_keep(0.0011f, a.px) +
                        0.03f * angelo_noise(make_float3(p.x * 210.0f + o, p.y * 6.0f, 3.5f)) + 0.03f * angelo_noise(make_float3(p.x * 6.0f, p.y * 210.0f + o, 5.5f));
    const float fold = angelo_noise(make_float3(p.x * 11.0f + o, p.y * 11.0f, 9.5f));
    out.c = a.tint * mix(0.86f, fine, k) * bands; out.r = 0.92f; out.h = 0.00011f * up * hole * k + 0.0005f * fold; return out;
  }
  if (a.matter == 15u) {
    const float o = angelo_own(a.seed, 1) * 50.0f;
    if (a.face != 0u || a.n.z < 0.5f) {
      const float f = angelo_noise(make_float3(p.x * 700.0f + o, p.y * 260.0f, p.z * 1900.0f)) + 0.6f * angelo_noise(make_float3(p.x * 300.0f, p.y * 1100.0f + o, p.z * 2600.0f));
      out.c = mix(a.tint, make_float3(0.50f, 0.35f, 0.22f), 0.55f) * (1.0f + 0.14f * f); out.r = 0.98f; out.h = 0.00025f * f; return out;
    }
    const float2 d = make_float2(angelo_noise(make_float3(p.x * 40.0f + o, p.y * 40.0f, 1.5f)), angelo_noise(make_float3(p.x * 40.0f, p.y * 40.0f + o, 5.5f)));
    const float4 g = angelo_grains(make_float3(p.x * 620.0f + 2.2f * d.x + o, p.y * 980.0f + 2.2f * d.y, 0.5f));
    const float4 sml = angelo_grains(make_float3(p.x * 1500.0f + 1.5f * d.y, p.y * 1900.0f + o, 2.5f));
    const float k = angelo_keep(0.0014f, a.px); const float crease = angelo_ss(0.13f, 0.0f, g.x);
    const float fine = angelo_ss(0.12f, 0.0f, sml.x) * angelo_keep(0.0007f, a.px);
    const float cloud = angelo_fbm(make_float3(p.x * 13.0f + o, p.y * 13.0f, 3.5f));
    const float rub = angelo_ss(0.15f, 0.9f, angelo_fbm(make_float3(p.x * 8.0f, p.y * 8.0f + o, 8.5f)));
    const float shade = 1.0f + 0.20f * cloud - mix(0.075f, 0.34f * crease + 0.10f * fine, k) + 0.10f * (g.y - 0.5f) * k;
    float3 c = mix(a.tint * shade, make_float3(0.42f, 0.24f, 0.135f) * shade, 0.35f * rub * (1.0f - crease * k));
    const float line = angelo_ss(0.010f, 0.0f, fabsf(angelo_noise(make_float3(p.x * 26.0f + o, p.y * 7.0f, 2.5f)))) * angelo_ss(0.45f, 0.65f, angelo_noise(make_float3(p.x * 19.0f, p.y * 19.0f + o, 6.5f)));
    c = mix(c, make_float3(0.46f, 0.29f, 0.18f), 0.22f * line * k);
    out.c = c; out.r = 0.48f + 0.10f * rub + 0.08f * crease; out.h = -0.00010f * crease * k - 0.000022f * fine + 0.0006f * cloud; return out;
  }
  if (a.matter == 23u) {
    const float o = angelo_own(a.seed, 1) * 50.0f;
    const float f = angelo_noise(make_float3(p.x * 500.0f + o, p.y * 1500.0f, p.z * 2200.0f)) + 0.7f * angelo_noise(make_float3(p.x * 1700.0f, p.y * 420.0f + o, p.z * 2200.0f));
    const float k = angelo_keep(0.0011f, a.px);
    const float crepe = angelo_noise(make_float3(p.x * 5.0f + o, p.y * 70.0f, 2.5f));
    const float dust = angelo_ss(0.0f, 0.9f, angelo_fbm(make_float3(p.x * 6.0f, p.y * 6.0f + o, 5.5f)));
    out.c = mix(make_float3(0.021f, 0.020f, 0.019f) * (1.0f + 0.32f * f * k), make_float3(0.10f, 0.092f, 0.080f), 0.16f * dust);
    out.r = 0.88f; out.h = 0.000035f * f * k + 0.00030f * crepe + ((a.face == 2u) ? 0.0006f : 0.0f) * f; return out;
  }
  const float o = angelo_own(a.seed, 1) * 50.0f;
  const float2 w = make_float2(p.x, p.y) + 0.004f * make_float2(angelo_noise(make_float3(p.x * 90.0f + o, p.y * 90.0f, 1.5f)), angelo_noise(make_float3(p.x * 90.0f, p.y * 90.0f + o, 4.5f)));
  const float t1 = 1.0f - fminf(fabsf(angelo_noise(make_float3(w.x * 190.0f + o, w.y * 190.0f, 2.5f)) * 5.0f), 1.0f);
  const float t2 = 1.0f - fminf(fabsf(angelo_noise(make_float3(w.x * 520.0f, w.y * 520.0f + o, 6.5f)) * 5.0f), 1.0f);
  const float web = 0.6f * t1 * angelo_keep(0.003f, a.px) + 0.5f * t2 * angelo_keep(0.0012f, a.px);
  const float cloud = angelo_fbm(make_float3(p.x * 45.0f + o, p.y * 45.0f, 7.5f));
  const float2 skew = make_float2(p.x + 0.3f * p.y, p.y - 0.2f * p.x);
  const float fold = fmaxf(1.0f - fminf(fabsf(angelo_noise(make_float3(skew.x * 2.0f + o, skew.y * 17.0f, 3.5f)) * 5.0f), 1.0f),
                           1.0f - fminf(fabsf(angelo_noise(make_float3(skew.x * 13.0f, skew.y * 1.7f + o, 5.5f)) * 5.0f), 1.0f));
  out.c = a.tint * (0.95f + 0.05f * web + 0.025f * cloud); out.r = 0.42f;
  out.h = 0.000012f * web + 0.0008f * fold * fold + ((a.face == 2u) ? 0.0006f : 0.0f) * t1; return out;
}

ccl_device AngeloSolidRaw angelo_solid_raw(const AngeloSolidAt a, const float3 p)
{
  AngeloSolidRaw w;
  if (a.matter <= 3u) {
    AngeloWoodSpec kind = angelo_solid_pine();
    if (a.matter == 1u) { kind = angelo_solid_oak(); }
    if (a.matter == 2u) { kind = angelo_solid_maple(); }
    const AngeloSolidRaw wd = angelo_solid_wood(kind, a.seed, a.half_sz.z, a.px, p);
    if (a.face != 0u || a.matter == 0u) { w = angelo_solid_worked(a, p, wd); }
    else if (a.matter == 1u) { w = angelo_solid_scuffed(a, p, angelo_solid_varnish(wd, 0.34f, 0.55f)); }
    else if (a.matter == 2u) { w = angelo_solid_scuffed(a, p, angelo_solid_varnish(wd, 0.30f, 0.8f)); }
    else { w = angelo_solid_brushed(a, p); }
  }
  else if (a.matter == 5u) { w = angelo_solid_osb(a, p); }
  else if (a.matter == 6u) { w = angelo_solid_drywall(a, p); }
  else if (a.matter == 7u) { w = angelo_solid_brick(a, p); }
  else if (a.matter == 9u) { w = angelo_solid_concrete(a, p); }
  else if (a.matter == 8u || a.matter == 16u || a.matter == 17u || a.matter == 18u || a.matter == 25u) { w = angelo_solid_stone_mineral(a, p); }
  else if (angelo_solid_is_metal(a.matter)) { w = angelo_solid_metal(a, p); }
  else if (a.matter == 26u) { w = angelo_solid_floorboard(a, p); }
  else { w = angelo_solid_fittings(a, p); }

  const uint m = a.matter;
  if (a.burn > 0.0f) {
    const float3 at = p + make_float3(angelo_own(a.seed, 51) * 30.0f, 0.0f, 0.0f);
    const float b = clamp(a.burn * 1.25f + 0.28f * angelo_fbm(at * 11.0f) * fminf(a.burn * 6.0f, 1.0f), 0.0f, 1.0f);
    if (m <= 3u || m == 5u || m == 26u) {
      w.c = mix(w.c, w.c * 0.55f, angelo_ss(0.05f, 0.3f, b));
      w.c = mix(w.c, make_float3(0.075f, 0.034f, 0.016f), angelo_ss(0.15f, 0.45f, b) * 0.85f);
      const float3 q = make_float3(at.x * 62.0f, at.y * 120.0f, at.z * 120.0f);
      const float4 g = angelo_grains(q + make_float3(angelo_noise(q * 0.9f), angelo_noise(q * 0.9f + make_float3(9.0f, 0.0f, 0.0f)), 0.0f) * 0.3f);
      const float split = angelo_ss(0.13f, 0.0f, g.x); const float char_f = angelo_ss(0.45f, 0.75f, b);
      w.c = mix(w.c, mix(make_float3(0.017f, 0.016f, 0.017f) * (0.8f + 0.6f * g.y), make_float3(0.004f, 0.004f, 0.004f), split), char_f);
      w.c = mix(w.c, make_float3(0.30f, 0.29f, 0.28f), angelo_ss(0.94f, 1.0f, b) * angelo_ss(0.2f, 0.7f, angelo_noise(at * 70.0f)) * 0.35f);
      w.h += char_f * (0.0016f * angelo_ss(0.0f, 0.35f, g.x) - 0.0010f); w.r = mix(w.r, 0.55f, char_f * (1.0f - split));
    }
    else if (m == 7u || m == 8u || m == 9u || m == 11u || m == 16u || m == 17u || m == 18u || m == 25u) {
      w.c = mix(w.c, make_float3(0.018f, 0.017f, 0.016f), angelo_ss(0.1f, 0.8f, b) * 0.88f); w.r = mix(w.r, 0.95f, angelo_ss(0.1f, 0.5f, b));
    }
    else if (m == 6u || m == 12u) {
      const float gone = angelo_ss(0.42f, 0.55f, b);
      w.c = mix(w.c, make_float3(0.090f, 0.045f, 0.020f), angelo_ss(0.08f, 0.38f, b));
      w.c = mix(w.c, make_float3(0.012f, 0.011f, 0.011f), angelo_ss(0.30f, 0.44f, b));
      const float soot = 0.8f + 0.3f * angelo_noise(at * 9.0f);
      float craze = 0.0f; float3 under = make_float3(0.045f, 0.035f, 0.034f) * soot;
      if (m == 6u) { craze = angelo_ss(0.030f, 0.0f, angelo_grains(at * 32.0f + make_float3(0.4f * angelo_noise(at * 60.0f), 0.0f, 0.0f)).x); under = make_float3(0.40f, 0.385f, 0.37f) * ((1.0f - 0.45f * craze) * soot); }
      w.c = mix(w.c, under, gone); w.h -= gone * (0.00035f + 0.0003f * craze); w.r = mix(w.r, 0.95f, gone);
    }
    else if (angelo_solid_is_metal(m)) {
      w.c = mix(w.c, w.c * make_float3(0.95f, 0.68f, 0.32f), angelo_ss(0.10f, 0.28f, b) * 0.6f);
      w.c = mix(w.c, w.c * make_float3(0.34f, 0.44f, 0.78f), angelo_ss(0.28f, 0.46f, b) * 0.7f);
      w.c = mix(w.c, make_float3(0.040f, 0.036f, 0.034f), angelo_ss(0.45f, 0.80f, b)); w.r = mix(w.r, 0.85f, angelo_ss(0.35f, 0.80f, b));
    }
    else if (m == 13u || m == 14u || m == 15u || m == 23u || m == 24u) {
      const float crust = angelo_ss(0.40f, 0.70f, b); const float lump = angelo_fbm(at * 85.0f);
      w.c = mix(w.c, w.c * 0.5f, angelo_ss(0.04f, 0.22f, b));
      w.c = mix(w.c, angelo_min3(w.c, make_float3(0.055f, 0.028f, 0.014f)), angelo_ss(0.14f, 0.40f, b) * 0.85f);
      w.c = mix(w.c, make_float3(0.013f, 0.012f, 0.012f) * (1.0f + 0.5f * lump), crust); w.h += crust * 0.0010f * lump; w.r = mix(w.r, 0.70f, crust);
    }
    else {
      const bool tar = (m == 10u);
      w.c = mix(w.c, make_float3(0.045f, 0.030f, 0.022f), angelo_ss(0.1f, 0.45f, b));
      w.c = mix(w.c, tar ? make_float3(0.012f, 0.011f, 0.011f) : make_float3(0.13f, 0.125f, 0.12f), angelo_ss(0.45f, 0.8f, b));
      w.r = mix(w.r, tar ? 0.45f : 0.95f, angelo_ss(0.4f, 0.8f, b));
    }
  }
  if (a.wet > 0.0f) {
    float drinks = 0.8f;
    if (a.face == 0u && m >= 1u && m <= 4u) { drinks = 0.15f; }
    if (m == 11u || m == 18u || m == 24u || angelo_solid_is_metal(m)) { drinks = 0.0f; }
    if ((m == 16u || m == 17u) && a.face == 0u) { drinks = 0.15f; }
    if (m == 23u) { drinks = 0.3f; }
    if (m == 25u || (m >= 6u && m <= 9u)) { drinks = 1.0f; }
    if (m == 10u) { drinks = 0.5f; }
    w.c = mix(w.c, angelo_pow3(w.c, make_float3(1.25f, 1.25f, 1.25f)) * 0.72f, drinks * fminf(a.wet, 1.0f));
    w.r = mix(w.r, fminf(w.r, 0.25f), angelo_ss(0.6f, 1.0f, a.wet) * 0.8f);
  }
  return w;
}

ccl_device_noinline void svm_node_tex_angelo_solid(const ccl_private ShaderData *sd,
                                                   const uint32_t path_flag,
                                                   ccl_private float *ccl_restrict stack,
                                                   const ccl_global SVMNodeTexAngeloSolid &ccl_restrict node)
{
  const float3 co = stack_load_float3(stack, node.coordinates);
  const float3 n_in = stack_load(stack, node.normal);
  const float sc = fmaxf(fabsf(stack_load(stack, node.scale)), 1e-4f);
  const float min_fp = fmaxf(stack_load(stack, node.min_footprint), 0.00005f);
  const float3 sp = co * sc;
  const float3 n_z = (dot(n_in, n_in) > 1e-8f) ? normalize(n_in) : sd->N;

  AngeloSolidAt a;
  a.p = angelo_to_yup(sp);
  a.n = normalize(angelo_to_yup(n_z));
  a.half_sz = angelo_max3(angelo_abs3(angelo_to_yup(stack_load(stack, node.half_size))), make_float3(0.005f, 0.005f, 0.005f));
  a.tint = stack_load(stack, node.tint);
  a.matter = uint(clamp(node.matter, 0, 26));
  a.seed = uint(max(int(stack_load(stack, node.seed) + 0.5f), 0));
  a.face = uint(clamp(node.face_mode, 0, 2));
  a.px = angelo_svm_px(sd, path_flag, sc, min_fp);
  a.burn = clamp(stack_load(stack, node.burn), 0.0f, 1.0f);
  a.wet = clamp(stack_load(stack, node.wet), 0.0f, 1.0f);
  a.wear = clamp(stack_load(stack, node.wear), 0.0f, 1.0f);

  const AngeloSolidRaw w = angelo_solid_raw(a, a.p);
  if (stack_valid(node.color_offset)) {
    stack_store_float3(stack, node.color_offset, clamp(w.c, make_float3(0.003f, 0.003f, 0.003f), make_float3(0.92f, 0.92f, 0.92f)));
  }
  if (stack_valid(node.normal_offset)) {
    const float e = fmaxf(a.px, 0.00012f);
    const float3 t = (fabsf(a.n.x) < 0.8f) ? make_float3(1.0f, 0.0f, 0.0f) : make_float3(0.0f, 1.0f, 0.0f);
    const float3 u = normalize(t - a.n * dot(t, a.n));
    const float3 v = cross(a.n, u);
    const float hu = (angelo_solid_raw(a, a.p + u * e).h - w.h) / e;
    const float hv = (angelo_solid_raw(a, a.p + v * e).h - w.h) / e;
    stack_store_float3(stack, node.normal_offset, normalize(angelo_to_zup(normalize(a.n - u * hu - v * hv))));
  }
  if (stack_valid(node.roughness_offset)) {
    stack_store_float(stack, node.roughness_offset, clamp(w.r, 0.04f, 1.0f));
  }
  if (stack_valid(node.height_offset)) {
    stack_store_float(stack, node.height_offset, w.h);
  }
  if (stack_valid(node.metallic_offset)) {
    float met = 0.0f;
    if (angelo_solid_is_metal(a.matter)) {
      const float rusty = (a.matter == 22u && a.face == 0u) ? angelo_solid_rust(a, a.p) : 0.0f;
      met = (1.0f - rusty) * (1.0f - angelo_ss(0.35f, 0.65f, a.burn));
    }
    stack_store_float(stack, node.metallic_offset, met);
  }
}

CCL_NAMESPACE_END
