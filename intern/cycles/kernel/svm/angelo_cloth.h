/* SPDX-FileCopyrightText: 2026 Andreas Xirtus (xirtus/Matsynth)
 * SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: MPL-2.0 */

/* Infinite-resolution woven cloth, knitted loops, velvet/plush pile & leather/vinyl hide SVM kernel
 * ported from Matsynth cloth/knit/pile/hide.wgsl (commit 8b407c5, MPL-2.0) for Cycles. */

#pragma once

#include "kernel/svm/angelo_tools.h"

CCL_NAMESPACE_BEGIN

struct AngeloClothSpec {
  int bind, draft, knit;
  bool felt;
  float2 pitch, yarn;
  float net, silver, pile, wale, slub, torn;
  float crimp, plies, twist, hand, fibre, nap, gaps;
  float3 warp, weft, fleck;
  float odd, sheen, gloss;
};

struct AngeloClothSpot {
  float2 uv;
  float px;
  uint seed;
  float width, wear, rip;
};

struct AngeloClothRaw {
  float3 c;
  float h, open_f, cover;
  float2 along;
  float metal;
};

struct AngeloClothHair { float z, t; float2 way; };
struct AngeloClothYarn { float3 c; float h, lean; };
struct AngeloKnitTop { float z, d, s, r; float2 way; int col, row; };
struct AngeloPileSpec { float high, pitch, lean, crush, stray, thick, gloss; };
struct AngeloHideSpec { float pad, deep, wrinkle, cloud, rough; };

ccl_device_inline uint angelo_cloth_rol(const uint h, const uint k) { return (h << k) | (h >> (32u - k)); }
ccl_device_inline int angelo_cloth_mod(const int a, const int n) { return ((a % n) + n) % n; }

ccl_device AngeloClothSpec angelo_cloth_kind(const uint k)
{
  AngeloClothSpec c;
  c.bind = 0; c.draft = 0; c.felt = false; c.knit = 0;
  c.pitch = make_float2(0.0005f, 0.0005f); c.net = 0.0f; c.silver = 0.0f; c.pile = 0.0f; c.wale = 0.0f;
  c.slub = 0.0f; c.torn = 0.0f; c.yarn = make_float2(0.00042f, 0.00042f); c.crimp = 0.5f; c.plies = 1.0f;
  c.twist = 700.0f; c.hand = 0.3f; c.fibre = 0.00002f; c.nap = 0.1f; c.gaps = 0.0f;
  c.warp = make_float3(0.55f, 0.50f, 0.40f); c.weft = c.warp; c.fleck = c.warp;
  c.odd = 0.0f; c.sheen = 0.10f; c.gloss = 0.0f;

  if (k == 0u) { c.draft = 1; c.pitch = make_float2(0.00165f, 0.0036f); c.yarn = make_float2(0.0021f, 0.0019f); c.crimp = 1.0f; c.plies = 2.0f; c.twist = 150.0f; c.hand = 0.9f; c.fibre = 0.00008f; c.nap = 0.55f; c.gaps = 0.012f; c.warp = make_float3(0.030f, 0.022f, 0.017f); c.weft = make_float3(0.026f, 0.019f, 0.015f); c.fleck = make_float3(0.30f, 0.24f, 0.17f); c.odd = 0.07f; }
  else if (k == 1u) { c.draft = 2; c.pitch = make_float2(0.0013f, 0.0032f); c.yarn = make_float2(0.00165f, 0.0015f); c.crimp = 1.0f; c.plies = 2.0f; c.twist = 230.0f; c.hand = 0.6f; c.fibre = 0.000032f; c.nap = 0.35f; c.warp = make_float3(0.27f, 0.022f, 0.018f); c.weft = make_float3(0.05f, 0.035f, 0.028f); c.fleck = make_float3(0.55f, 0.40f, 0.30f); c.odd = 0.03f; c.sheen = 0.22f; }
  else if (k == 2u) { c.draft = 3; c.pitch = make_float2(0.0034f, 0.0012f); c.yarn = make_float2(0.0015f, 0.0016f); c.crimp = 0.0f; c.plies = 2.0f; c.twist = 260.0f; c.hand = 0.6f; c.fibre = 0.00003f; c.nap = 0.3f; c.warp = make_float3(0.45f, 0.38f, 0.27f); c.weft = make_float3(0.27f, 0.030f, 0.022f); c.fleck = make_float3(0.5f, 0.36f, 0.27f); c.odd = 0.03f; c.sheen = 0.22f; }
  else if (k == 3u) { c.pitch = make_float2(0.00062f, 0.00066f); c.yarn = make_float2(0.00052f, 0.00054f); c.hand = 0.7f; c.nap = 0.12f; c.warp = make_float3(0.52f, 0.45f, 0.33f); c.weft = make_float3(0.55f, 0.48f, 0.36f); c.fleck = make_float3(0.40f, 0.33f, 0.22f); c.odd = 0.05f; c.sheen = 0.05f; }
  else if (k == 4u) { c.pitch = make_float2(0.00095f, 0.0011f); c.yarn = make_float2(0.00098f, 0.00098f); c.plies = 2.0f; c.twist = 420.0f; c.hand = 0.25f; c.warp = make_float3(0.62f, 0.56f, 0.45f); c.weft = make_float3(0.60f, 0.54f, 0.43f); c.fleck = make_float3(0.45f, 0.38f, 0.28f); c.odd = 0.02f; c.sheen = 0.06f; }
  else if (k == 5u) { c.bind = 1; c.pitch = make_float2(0.0009f, 0.00095f); c.yarn = make_float2(0.00095f, 0.00095f); c.twist = 480.0f; c.hand = 0.35f; c.fibre = 0.000025f; c.nap = 0.8f; c.warp = make_float3(0.055f, 0.060f, 0.075f); c.weft = make_float3(0.20f, 0.20f, 0.21f); c.fleck = make_float3(0.38f, 0.36f, 0.33f); c.odd = 0.06f; c.sheen = 0.30f; }
  else if (k == 6u) { c.felt = true; c.pitch = make_float2(0.004f, 0.004f); c.fibre = 0.00003f; c.nap = 1.0f; c.warp = make_float3(0.36f, 0.30f, 0.22f); c.weft = make_float3(0.22f, 0.17f, 0.12f); c.fleck = make_float3(0.62f, 0.55f, 0.44f); c.odd = 0.18f; c.sheen = 0.35f; }
  else if (k == 7u) { c.bind = 2; c.pitch = make_float2(0.00028f, 0.0004f); c.yarn = make_float2(0.00031f, 0.00031f); c.twist = 900.0f; c.hand = 0.05f; c.nap = 0.0f; c.warp = make_float3(0.42f, 0.035f, 0.055f); c.weft = make_float3(0.38f, 0.03f, 0.05f); c.fleck = make_float3(0.5f, 0.06f, 0.08f); c.sheen = 0.04f; c.gloss = 1.0f; }
  else if (k == 8u) { c.pitch = make_float2(0.0024f, 0.0021f); c.yarn = make_float2(0.0024f, 0.0022f); c.crimp = 0.45f; c.plies = 2.0f; c.twist = 190.0f; c.hand = 0.35f; c.fibre = 0.00003f; c.nap = 0.30f; c.warp = make_float3(0.055f, 0.075f, 0.115f); c.weft = make_float3(0.16f, 0.20f, 0.27f); c.fleck = make_float3(0.30f, 0.34f, 0.40f); c.odd = 0.05f; c.sheen = 0.12f; }
  else if (k == 9u) { c.knit = 1; c.pitch = make_float2(0.00064f, 0.00050f); c.yarn = make_float2(0.00031f, 0.00031f); c.twist = 800.0f; c.hand = 0.25f; c.fibre = 0.000016f; c.nap = 0.10f; c.warp = make_float3(0.60f, 0.59f, 0.56f); c.weft = c.warp; c.fleck = c.warp; c.sheen = 0.06f; }
  else if (k >= 10u && k <= 13u) {
    c.pitch = make_float2(0.0046f, 0.0036f); c.yarn = make_float2(0.0021f, 0.0021f); c.plies = 4.0f; c.twist = 85.0f; c.hand = 0.45f; c.fibre = 0.000026f; c.nap = 0.55f;
    c.warp = make_float3(0.60f, 0.52f, 0.38f); c.weft = c.warp; c.fleck = make_float3(0.36f, 0.28f, 0.18f); c.odd = 0.03f; c.sheen = 0.25f;
    if (k == 10u) { c.knit = 1; c.warp = make_float3(0.115f, 0.175f, 0.20f); c.weft = c.warp; c.fleck = make_float3(0.42f, 0.42f, 0.38f); }
    else if (k == 11u) { c.knit = 3; }
    else if (k == 12u) { c.knit = 4; }
    else { c.knit = 5; c.warp = make_float3(0.050f, 0.070f, 0.105f); c.weft = make_float3(0.62f, 0.55f, 0.42f); c.fleck = make_float3(0.30f, 0.055f, 0.040f); c.odd = 0.0f; }
  }
  else if (k == 14u) { c.knit = 1; c.pitch = make_float2(0.0092f, 0.0078f); c.yarn = make_float2(0.0024f, 0.0024f); c.plies = 2.0f; c.twist = 70.0f; c.hand = 0.9f; c.fibre = 0.00003f; c.nap = 2.2f; c.warp = make_float3(0.50f, 0.25f, 0.22f); c.weft = c.warp; c.fleck = make_float3(0.75f, 0.55f, 0.50f); c.odd = 0.12f; c.sheen = 0.55f; }
  else if (k == 15u) { c.pitch = make_float2(0.00118f, 0.00124f); c.yarn = make_float2(0.00092f, 0.00098f); c.hand = 1.0f; c.slub = 0.45f; c.fibre = 0.00004f; c.nap = 0.35f; c.gaps = 0.35f; c.warp = make_float3(0.42f, 0.335f, 0.20f); c.weft = make_float3(0.45f, 0.365f, 0.23f); c.fleck = make_float3(0.24f, 0.175f, 0.09f); c.odd = 0.10f; c.sheen = 0.04f; }
  else if (k == 16u) { c.pitch = make_float2(0.00022f, 0.00036f); c.yarn = make_float2(0.00020f, 0.00034f); c.crimp = 0.55f; c.twist = 90.0f; c.hand = 0.30f; c.slub = 1.0f; c.fibre = 0.000012f; c.nap = 0.0f; c.warp = make_float3(0.52f, 0.10f, 0.13f); c.weft = make_float3(0.62f, 0.24f, 0.20f); c.fleck = make_float3(0.7f, 0.3f, 0.3f); c.sheen = 0.03f; c.gloss = 0.85f; }
  else if (k == 17u) { c.bind = 2; c.pitch = make_float2(0.00016f, 0.00024f); c.yarn = make_float2(0.00018f, 0.00018f); c.twist = 60.0f; c.hand = 0.03f; c.fibre = 0.000012f; c.nap = 0.0f; c.warp = make_float3(0.025f, 0.22f, 0.42f); c.weft = make_float3(0.02f, 0.19f, 0.37f); c.fleck = make_float3(0.1f, 0.3f, 0.5f); c.sheen = 0.03f; c.gloss = 1.0f; }
  else if (k == 18u) { c.draft = 4; c.pitch = make_float2(0.0019f, 0.0021f); c.yarn = make_float2(0.0019f, 0.0021f); c.plies = 2.0f; c.twist = 150.0f; c.hand = 1.0f; c.slub = 0.45f; c.fibre = 0.000022f; c.nap = 0.7f; c.warp = make_float3(0.24f, 0.03f, 0.09f); c.weft = c.warp; c.fleck = make_float3(0.75f, 0.52f, 0.30f); c.odd = 0.05f; c.sheen = 0.15f; c.gloss = 0.55f; }
  else if (k == 19u) { c.pitch = make_float2(0.00030f, 0.00033f); c.yarn = make_float2(0.00029f, 0.00031f); c.twist = 500.0f; c.hand = 0.10f; c.fibre = 0.000014f; c.nap = 0.04f; c.warp = make_float3(0.05f, 0.13f, 0.12f); c.weft = c.warp; c.fleck = c.warp; c.sheen = 0.04f; c.gloss = 0.35f; }
  else if (k == 20u || k == 21u) {
    c.bind = 3; c.pitch = make_float2(0.00072f, 0.00105f); c.yarn = make_float2(0.00078f, 0.00086f); c.crimp = 0.72f; c.twist = 520.0f; c.hand = 0.75f; c.slub = 0.25f; c.nap = 0.12f;
    c.warp = make_float3(0.030f, 0.055f, 0.125f); c.weft = make_float3(0.58f, 0.57f, 0.53f); c.fleck = make_float3(0.30f, 0.38f, 0.48f); c.odd = 0.05f; c.sheen = 0.06f;
    if (k == 21u) { c.torn = 1.0f; c.warp = make_float3(0.115f, 0.175f, 0.29f); c.weft = make_float3(0.60f, 0.60f, 0.57f); c.fleck = make_float3(0.52f, 0.56f, 0.60f); }
  }
  else if (k == 22u) { c.pile = 0.0011f; c.wale = 0.0026f; c.fibre = 0.000022f; c.nap = 0.0f; c.warp = make_float3(0.22f, 0.095f, 0.030f); c.weft = make_float3(0.10f, 0.045f, 0.016f); c.fleck = make_float3(0.36f, 0.19f, 0.08f); c.odd = 0.04f; c.sheen = 0.55f; }
  else if (k == 23u) { c.pile = 0.0015f; c.fibre = 0.000014f; c.nap = 0.0f; c.warp = make_float3(0.115f, 0.010f, 0.035f); c.weft = make_float3(0.05f, 0.004f, 0.015f); c.fleck = make_float3(0.30f, 0.05f, 0.10f); c.sheen = 0.95f; }
  else if (k == 24u) { c.pile = 0.0021f; c.hand = 0.9f; c.fibre = 0.000018f; c.nap = 0.0f; c.warp = make_float3(0.035f, 0.115f, 0.125f); c.weft = make_float3(0.015f, 0.055f, 0.060f); c.fleck = make_float3(0.12f, 0.30f, 0.32f); c.odd = 0.02f; c.sheen = 0.75f; }
  else if (k == 25u) { c.net = 0.0085f; c.yarn = make_float2(0.00055f, 0.00055f); c.plies = 2.0f; c.twist = 900.0f; c.hand = 0.15f; c.nap = 0.0f; c.warp = make_float3(0.014f, 0.013f, 0.015f); c.weft = c.warp; c.fleck = c.warp; c.gloss = 0.10f; }
  else { c.net = 0.0021f; c.silver = (k >= 27u) ? 2.0f : 1.0f; c.yarn = make_float2(0.00036f, 0.00036f); c.hand = 0.4f; c.nap = 0.0f; c.warp = make_float3(0.018f, 0.016f, 0.017f); c.weft = c.warp; c.fleck = c.warp; }
  return c;
}

ccl_device AngeloPileSpec angelo_pile_kind(const uint k)
{
  AngeloPileSpec p;
  if (k == 0u) { p.high = 0.0015f; p.pitch = 0.00055f; p.lean = 0.30f; p.crush = 0.45f; p.stray = 0.22f; p.thick = 5.0f; p.gloss = 0.150f; }
  else if (k == 1u) { p.high = 0.0032f; p.pitch = 0.0009f; p.lean = 0.38f; p.crush = 0.55f; p.stray = 0.30f; p.thick = 6.0f; p.gloss = 0.120f; }
  else if (k == 2u) { p.high = 0.0012f; p.pitch = 0.0007f; p.lean = 0.25f; p.crush = 0.30f; p.stray = 0.45f; p.thick = 4.0f; p.gloss = 0.050f; }
  else if (k == 3u) { p.high = 0.0070f; p.pitch = 0.0026f; p.lean = 0.32f; p.crush = 0.25f; p.stray = 0.60f; p.thick = 7.0f; p.gloss = 0.040f; }
  else { p.high = 0.0002f; p.pitch = 0.00025f; p.lean = 0.0f; p.crush = 0.0f; p.stray = 0.20f; p.thick = 9.0f; p.gloss = 0.260f; }
  return p;
}

ccl_device AngeloHideSpec angelo_hide_kind(const uint k)
{
  AngeloHideSpec h;
  if (k == 0u) { h.pad = 0.00125f; h.deep = 0.00009f; h.wrinkle = 0.45f; h.cloud = 0.25f; h.rough = 0.42f; }
  else if (k == 1u) { h.pad = 0.0019f; h.deep = 0.00012f; h.wrinkle = 1.0f; h.cloud = 1.0f; h.rough = 0.36f; }
  else if (k == 2u) { h.pad = 0.00095f; h.deep = 0.00007f; h.wrinkle = 0.15f; h.cloud = 0.0f; h.rough = 0.34f; }
  else { h.pad = 0.00060f; h.deep = 0.00003f; h.wrinkle = 0.25f; h.cloud = 0.5f; h.rough = 0.30f; }
  return h;
}

ccl_device_inline float angelo_cloth_lift(const int b, const int i, const int j)
{
  bool up = (angelo_cloth_mod(i + j, 2) == 0);
  if (b == 1) { up = angelo_cloth_mod(i + j, 4) < 2; }
  if (b == 2) { up = angelo_cloth_mod(i * 2 + j, 5) != 0; }
  if (b == 3) { up = angelo_cloth_mod(i - j, 4) != 0; }
  return up ? 1.0f : -1.0f;
}

ccl_device AngeloClothHair angelo_cloth_strewn(const float2 q, const int n, const float r, const int seed)
{
  const float2 c = angelo_floor2(q);
  AngeloClothHair best; best.z = -1.0f; best.t = 0.0f; best.way = make_float2(1.0f, 0.0f);
  for (int k = 0; k < 9; k++) {
    const float2 cell = c + make_float2(float(k % 3 - 1), float(k / 3 - 1));
    for (int m = 0; m < n; m++) {
      const uint h = angelo_hash(int(cell.x), int(cell.y), seed + m);
      const float3 a = angelo_three(h);
      const float3 b = angelo_three((h * 0x9e3779b1u) ^ (h >> 13u));
      const float s = sinf(b.x * 6.2831853f); const float co = cosf(b.x * 6.2831853f);
      const float2 d = q - cell - make_float2(a.x, a.y);
      const float x = d.x * co + d.y * s; const float y = d.y * co - d.x * s;
      const float k1 = (b.y - 0.5f) * 2.4f;
      const float line_f = k1 * (x * x - 0.2f) + 0.05f * sinf(x * 9.0f + a.z * 6.2831853f);
      const float slope = 2.0f * k1 * x + 0.45f * cosf(x * 9.0f + a.z * 6.2831853f);
      const float l = sqrtf(1.0f + slope * slope);
      const float off = fabsf(y - line_f) / l;
      if (fabsf(x) < 0.95f && off < r) {
        const float z = b.z + 0.10f * sqrtf(fmaxf(1.0f - (off / r) * (off / r), 0.0f)) - 0.35f * fabsf(x);
        if (z > best.z) { best.z = fmaxf(z, 0.0f); best.t = a.z; best.way = make_float2(co - s * slope, s + co * slope) / l; }
      }
    }
  }
  return best;
}

ccl_device AngeloClothYarn angelo_cloth_spun(
    const AngeloClothSpec c, const float3 dye, const float d, const float s, const float r, const float r0, const int id, const uint seed, const float px)
{
  const float phi = asinf(clamp(d, -1.0f, 1.0f));
  const float lot = angelo_unit(angelo_hash(id, int(seed), 311));
  const float slow = angelo_noise(make_float3(s * 23.0f, float(id) * 3.7f, 0.5f));
  float3 col = dye * (1.0f + 0.34f * c.hand * (lot - 0.5f) + 0.20f * c.hand * slow);
  float h = 0.0f;
  float lean = c.twist * r0 * 1.2f;
  if (c.plies > 1.5f) {
    const float turns = (phi / 6.2831853f + c.twist * s + lot) * c.plies;
    const float q = angelo_fract(turns);
    const float round_f = sqrtf(fmaxf(1.0f - (2.0f * q - 1.0f) * (2.0f * q - 1.0f), 0.0f));
    const float k = angelo_keep(2.0f * r, px);
    h += k * 0.30f * r * (round_f - 1.0f);
    const float ply = angelo_unit(angelo_hash(int(floorf(turns)) & 1, id, 17));
    col *= 1.0f + k * (0.24f * (ply - 0.5f) - 0.38f * (1.0f - round_f) * (1.0f - round_f));
    lean = c.twist * 6.2831853f * r0 * 0.55f;
  }
  const float across = phi * r0 - lean * s;
  const float own = float(id) * 1.37f + float(seed) * 0.31f;
  const float kb = angelo_keep(c.fibre * 10.0f, px);
  const float kf = angelo_keep(c.fibre * 2.6f, px);
  if (kb > 0.0f) { const float n = angelo_noise(make_float3(across / (c.fibre * 5.0f), s / (c.fibre * 90.0f), own)); h += kb * 1.5f * c.fibre * n; col *= 1.0f + 0.42f * kb * n; }
  const float w = c.fibre * 1.3f;
  float odd = c.odd;
  if (kf > 0.0f) {
    const float n = angelo_noise(make_float3(across / w, s / (c.fibre * 70.0f), own + 9.0f));
    h += kf * 0.9f * c.fibre * n; col *= 1.0f + 0.45f * kf * n;
    const float pick = angelo_noise(make_float3(across / (w * 1.5f), s / (c.fibre * 220.0f), own + 31.0f));
    const float t = 0.08f - 0.118f * logf(fmaxf(c.odd, 1e-4f));
    odd = mix(c.odd, angelo_ss(t - 0.06f, t + 0.06f, pick), kf);
  }
  AngeloClothYarn res; res.c = mix(col, c.fleck, odd); res.h = h; res.lean = lean; return res;
}

ccl_device_inline float3 angelo_knit_bend(const int k)
{
  const float t = float(k) / 16.0f * 6.2831853f;
  const float z = cosf(2.0f * t);
  return make_float3(t / 6.2831853f + 0.27f * sinf(2.0f * t), 0.5f - 0.5f * 2.05f * cosf(t), -0.52f * z * (1.5f - 0.5f * z * z) + 0.48f * cosf(t));
}

ccl_device float angelo_knit_turned(const int k, const int i, const int j)
{
  bool up = true;
  if (k == 2) { up = false; }
  if (k == 3) { up = angelo_cloth_mod(i, 4) < 2; }
  if (k == 4) { const int c = angelo_cloth_mod(i, 20); if (c < 10) { up = false; } else if (c != 14 && c != 15) { up = angelo_cloth_mod(i + j, 2) == 0; } }
  return up ? 1.0f : -1.0f;
}

ccl_device int angelo_knit_isle(const int i, const int j)
{
  const int r = angelo_cloth_mod(j, 28);
  const int x = abs(angelo_cloth_mod(i, 12) - 6);
  if (r <= 10) { const int y = abs(r - 5); const int m = max(x, y); const int n = min(x, y); if (m <= 5 && n >= 1 && m - n <= 2 && m + n > 2) { return 1; } return (x == 6 && y < 2) ? 2 : 0; }
  if (r == 12 || r == 26) { return 2; }
  if (r == 14 || r == 24) { return (angelo_cloth_mod(i, 4) == 2) ? 1 : 0; }
  if (r >= 16 && r <= 22) { const int z = abs(angelo_cloth_mod(i, 6) - 3); const int y = r - 17; if (y == z || y == z + 1) { return 1; } return (y == z + 2) ? 2 : 0; }
  return 0;
}

ccl_device AngeloKnitTop angelo_knit_loops(const AngeloClothSpec c, const float2 p, const int turn, const uint seed)
{
  const float w = c.pitch.x; const float h = c.pitch.y; const float yarn = 0.5f * c.yarn.x;
  AngeloKnitTop best; best.z = -1.0f; best.d = 0.0f; best.s = 0.0f; best.r = yarn; best.way = make_float2(0.0f, 1.0f); best.col = 0; best.row = 0;
  const int i0 = int(floorf(p.x)); const int j0 = int(floorf(p.y));
  for (int dj = -1; dj <= 1; dj++) {
    const int j = j0 + dj;
    for (int di = -1; di <= 1; di++) {
      const int i = i0 + di;
      const uint own = angelo_hash(i, j, 911 + int(seed));
      const float slack = c.hand * (angelo_unit(own) - 0.5f);
      const float twisted = c.hand * (angelo_unit(angelo_cloth_rol(own, 21u)) - 0.5f);
      const float2 q = make_float2((p.x - float(i)) * w, (p.y - float(j) - 0.10f * c.hand * (angelo_unit(angelo_cloth_rol(own, 11u)) - 0.5f)) * h);
      const float reach = 1.25f * yarn;
      if (q.x < -reach || q.x > w + reach) { continue; }
      const float own_way = angelo_knit_turned(turn, i, j);
      const float left_way = 0.5f * (own_way + angelo_knit_turned(turn, i - 1, j));
      const float right_way = 0.5f * (own_way + angelo_knit_turned(turn, i + 1, j));
      float run = 0.0f; float3 a_pt = make_float3(0.0f, 0.0f, 0.0f);
      AngeloKnitTop near_t; near_t.z = 0.0f; near_t.d = 9.0f; near_t.s = 0.0f; near_t.r = yarn; near_t.way = make_float2(0.0f, 1.0f); near_t.col = i; near_t.row = j;
      for (int k = 0; k <= 16; k++) {
        float3 b_pt = angelo_knit_bend(k);
        const float t = float(k) / 16.0f;
        const float e = angelo_ss(0.0f, 0.14f, t) * angelo_ss(0.0f, 0.14f, 1.0f - t);
        const float way = mix((t > 0.5f) ? right_way : left_way, own_way, e);
        b_pt = make_float3((b_pt.x + 0.10f * slack * sinf(2.0f * t * 6.2831853f)) * w, b_pt.y * h, (b_pt.z * way + 0.16f * twisted * sinf(t * 6.2831853f)) * 2.0f * yarn);
        if (k > 0) {
          const float2 g = make_float2(b_pt.x - a_pt.x, b_pt.y - a_pt.y);
          const float l2 = fmaxf(dot(g, g), 1e-12f);
          const float2 o = make_float2(q.x - a_pt.x, q.y - a_pt.y);
          const float f = clamp(dot(o, g) / l2, 0.0f, 1.0f);
          const float l = sqrtf(l2);
          const float long_d = sqrtf(l2 + (b_pt.z - a_pt.z) * (b_pt.z - a_pt.z));
          const float far_d = len(o - g * f);
          const float ph = (t - (1.0f - f) / 16.0f) * 6.2831853f;
          const float r = yarn * (1.0f + 0.20f * slack) * (0.90f + 0.22f * sinf(ph) * sinf(ph)) * (1.0f - 0.13f * cosf(ph));
          if (far_d / r < fabsf(near_t.d)) {
            const float left_s = (g.x * o.y - g.y * o.x > 0.0f) ? -1.0f : 1.0f;
            near_t.z = mix(a_pt.z, b_pt.z, f); near_t.d = left_s * far_d / r; near_t.s = run + f * long_d; near_t.r = r; near_t.way = g / l;
          }
          run += long_d;
          if ((k + 2) % 4 == 0 || k == 16) {
            if (fabsf(near_t.d) < 1.0f) { near_t.z += 0.80f * near_t.r * sqrtf(fmaxf(1.0f - near_t.d * near_t.d, 0.0f)); if (near_t.z > best.z) { best = near_t; } }
            near_t.d = 9.0f;
          }
        }
        a_pt = b_pt;
      }
      if (best.col == i && best.row == j && best.z > -1.0f) { best.s += float(angelo_cloth_mod(i, 64)) * run; }
    }
  }
  return best;
}

ccl_device AngeloClothRaw angelo_cloth_eval(const AngeloClothSpec c, const AngeloClothSpot a)
{
  const float s = float(a.seed) * 0.713f;
  AngeloClothRaw out;
  out.c = c.warp; out.h = 0.0f; out.open_f = 0.80f; out.cover = 1.0f; out.along = make_float2(0.0f, 1.0f); out.metal = 0.0f;

  if (c.felt) {
    const float u = a.uv.x; const float v = a.uv.y;
    const float3 w = make_float3(u * 55.0f, v * 55.0f, s);
    const float3 q = make_float3(u * 28.0f + 0.9f * angelo_noise(w), v * 28.0f + 0.9f * angelo_noise(w + make_float3(5.0f, 9.0f, 0.0f)), s + 2.0f);
    const float cloud = angelo_ss(-0.55f, 0.65f, angelo_fbm(q));
    const float lump = angelo_noise(make_float3(u * 260.0f, v * 260.0f, s + 4.0f)) * angelo_keep(0.004f, a.px);
    const float lay = 0.00040f * angelo_noise(make_float3(u * 90.0f, v * 90.0f, s + 6.0f)) + 0.00026f * lump;
    const float3 base = mix(c.weft, c.warp, cloud);
    out.c = mix(base, c.fleck, c.odd * 0.6f); out.h = lay; out.open_f = 0.88f; out.along = make_float2(0.7071f, 0.7071f);
    const float k = angelo_keep(c.fibre * 5.0f, a.px); const float kb = angelo_keep(c.fibre * 22.0f, a.px);
    if (kb > 0.0f) { const float n = angelo_noise(make_float3(q.x * 60.0f, q.y * 60.0f, s + 8.0f)) + 0.6f * angelo_noise(make_float3(u * 2900.0f, v * 2900.0f, s)); out.c *= 1.0f + 0.16f * kb * n; out.h += 0.00006f * kb * n; }
    if (k > 0.0f) {
      const AngeloClothHair f = angelo_cloth_strewn(make_float2(u / (c.pitch.x * 0.55f) + s, v / (c.pitch.x * 0.55f) - s), 7, 0.75f * c.fibre / (c.pitch.x * 0.55f), 1013);
      if (f.z >= 0.0f) { out.c = mix(out.c, (f.t < c.odd) ? c.fleck : base * (0.8f + 0.5f * f.t), k); out.h += k * c.fibre * (1.6f + 2.4f * f.z); out.along = f.way; }
    }
    return out;
  }
  if (c.net > 0.0f) {
    const float w = c.net; const float pull = 0.07f * w * c.hand;
    const float2 p = a.uv + pull * make_float2(angelo_noise(make_float3(a.uv.x / w * 0.8f, a.uv.y / w * 0.8f, s)), angelo_noise(make_float3(a.uv.x / w * 0.8f, a.uv.y / w * 0.8f, s + 4.0f)));
    const float row = w * sqrtf(0.75f);
    float l0 = 9.0f; float l1 = 9.0f; float2 a0 = make_float2(0.0f, 0.0f); float2 a1 = a0; int cx = 0, cy = 0;
    const int j0 = int(roundf(p.y / row));
    for (int j = j0 - 1; j <= j0 + 1; j++) {
      const float o = 0.5f * float(j & 1); const int i0 = int(floorf(p.x / w - o));
      for (int i = i0; i <= i0 + 1; i++) {
        const float2 d = p - make_float2((float(i) + o) * w, float(j) * row);
        const float l = len(d);
        if (l < l0) { l1 = l0; a1 = a0; l0 = l; a0 = d; cx = i; cy = j; } else if (l < l1) { l1 = l; a1 = d; }
      }
    }
    const float2 g = a0 - a1; const float2 e = g / fmaxf(len(g), 1e-9f);
    const float off = -0.5f * dot(a0 + a1, e); const float run = a0.y * e.x - a0.x * e.y;
    const float r = 0.5f * c.yarn.x; const float near_k = angelo_keep(4.0f * r, a.px);
    out.cover = fminf(4.0f * r / w, 0.9f);
    const float knot = angelo_ss(0.42f, 0.62f, fabsf(run) / (0.577f * w));
    const float t = fabsf(off) / (r * (1.0f + 0.9f * knot));
    if (near_k > 0.0f) {
      out.cover = mix(out.cover, angelo_ss(1.0f + a.px / r, 1.0f - 0.5f * a.px / r, t), near_k);
      if (t < 1.0f) {
        const int id = cx * 31 + cy;
        const AngeloClothYarn y = angelo_cloth_spun(c, c.warp, clamp(off / r, -1.0f, 1.0f), run, r, r, id, a.seed, a.px);
        out.c = mix(out.c, y.c, near_k); out.h = near_k * (r * sqrtf(fmaxf(1.0f - t * t, 0.0f)) * (1.0f + 0.6f * knot) + y.h);
        out.open_f = 0.95f - 0.35f * t * t * t; out.along = make_float2(-e.y - y.lean * e.x, e.x - y.lean * e.y) / sqrtf(1.0f + y.lean * y.lean);
      }
    }
    if (c.silver > 0.0f) {
      const uint h = angelo_hash(cx, cy, 6100 + int(a.seed)); const bool club = (c.silver > 1.5f);
      const bool on = ((angelo_cloth_mod(cx + cy, 2) == 0) != club) && angelo_unit(angelo_cloth_rol(h, 5u)) > 0.02f;
      const float3 silver_c = make_float3(0.88f, 0.85f, 0.78f); const float k = angelo_keep(1.6f * w, a.px);
      if (on && k > 0.0f) {
        const float m = (fabsf(a0.x) * 1.02f + fabsf(a0.y) * 0.92f) / (0.62f * w);
        out.metal = angelo_ss(1.0f + 0.5f * a.px / w, 0.92f - 0.5f * a.px / w, m) * k;
        out.c = mix(out.c, silver_c * (0.80f + 0.20f * angelo_unit(angelo_cloth_rol(h, 23u))), out.metal);
        out.h = mix(out.h, c.yarn.x - 0.05f * w * m * m * m * m, out.metal); out.cover = fmaxf(out.cover, out.metal);
      }
      const float far_m = (1.0f - k) * (club ? 0.70f : 0.40f);
      out.metal = fmaxf(out.metal, far_m); out.c = mix(out.c, silver_c * 0.85f, far_m); out.cover = out.cover + (1.0f - out.cover) * far_m;
    }
    return out;
  }
  if (c.pile > 0.0f) {
    const float u = a.uv.x; const float v = a.uv.y; float tip = 1.0f; float lean = 0.0f;
    const float near_k = angelo_keep(fmaxf(c.wale, 0.001f), a.px);
    if (c.wale > 0.0f) {
      const float x = u / c.wale + 0.035f * angelo_noise(make_float3(u / c.wale, v * 90.0f, s));
      const float d = (x - floorf(x) - 0.5f) * 2.0f;
      const float e = fmaxf(fabsf(d) + 0.05f * angelo_noise(make_float3(u * 5000.0f, v * 3200.0f, s + 2.0f)), 0.0f);
      tip = mix(0.72f, sqrtf(fmaxf(1.0f - powf(e / 0.90f, 3.2f), 0.0f)), near_k); lean = d * near_k;
    }
    const float stroke = angelo_noise(make_float3(u * 16.0f, v * 11.0f, s)) + 0.5f * angelo_noise(make_float3(u * 47.0f, v * 31.0f, s + 3.0f));
    const float tuft = c.fibre * 18.0f; const float k = angelo_keep(2.0f * tuft, a.px); const float kf = angelo_keep(4.0f * c.fibre, a.px);
    const float clump = angelo_noise(make_float3(u / tuft, v / tuft * 0.75f, s + 5.0f)) + 0.5f * angelo_noise(make_float3(u / tuft * 2.3f, v / tuft * 2.0f, s + 6.0f));
    const float grain = angelo_noise(make_float3(u / (c.fibre * 1.8f), v / (c.fibre * 3.0f), s + 7.0f));
    const float up = clamp(0.62f + 0.30f * k * clump + 0.26f * kf * grain, 0.0f, 1.0f);
    const float base = angelo_ss(0.0f, 0.35f, tip);
    const float3 body = mix(c.weft, c.warp, fminf(up * 1.35f, 1.0f));
    const float odd_f = (grain * kf > 0.42f) ? 0.5f : 0.0f;
    out.c = mix(c.weft * 0.9f, mix(body, c.fleck, odd_f * 0.35f + 0.10f * c.hand * fmaxf(stroke, 0.0f)), base);
    out.h = c.pile * (0.85f * tip * near_k + 0.10f * k * clump * tip + 0.05f * kf * grain) + 0.00008f * stroke;
    out.open_f = mix(0.18f, 0.58f + 0.40f * up, powf(fmaxf(base, 1e-4f), 0.7f)) * (1.0f + 0.10f * c.hand * stroke);
    out.along = normalize(make_float2(0.6f * lean + 0.8f * stroke, 1.0f)); return out;
  }
  if (c.knit > 0) {
    const float y = c.yarn.x; const float near_k = angelo_keep(1.5f * c.pitch.y, a.px); const float swell = angelo_keep(6.0f * c.pitch.x, a.px);
    const float drift = 1.0f + 0.09f * c.hand * angelo_noise(make_float3(a.uv.x * 7.0f, a.uv.y * 60.0f, s)) + 0.06f * c.hand * angelo_noise(make_float3(a.uv.x * 30.0f, a.uv.y * 30.0f, s + 5.0f));
    const float odd = (c.knit == 5) ? 0.0f : c.odd;
    const float3 mean = (c.knit == 5) ? (c.warp * 0.580357f + c.weft * 0.303571f + c.fleck * 0.116071f) : c.warp;
    const float3 far_c = mix(mean, c.fleck, odd) * drift;
    const float loose = angelo_ss(0.40f, 0.33f, c.yarn.x / c.pitch.x);
    out.c = far_c; out.cover = 1.0f - 0.14f * loose; out.open_f = 0.78f;
    const float x = a.uv.x / c.pitch.x; const float v = a.uv.y / c.pitch.y;
    float dome = 0.0f; float2 kp = make_float2(x, v);
    if (c.knit == 3) { const float q = 1.57079633f * (x - 1.0f); dome = 0.62f * y * cosf(q); kp.x = x - 0.21f * sinf(q); }
    else if (c.knit == 4) { const float col = x - floorf(x / 20.0f) * 20.0f; const float moss = angelo_ss(9.5f, 10.5f, col) * angelo_ss(0.0f, 0.8f, 20.0f - col); const float e = (col - 15.0f) / 1.35f; dome = y * (0.35f * moss + 0.35f * sqrtf(fmaxf(1.0f - e * e, 0.0f))); }
    if (near_k <= 0.0f) { out.h = dome * swell; return out; }
    const AngeloKnitTop t = angelo_knit_loops(c, kp, c.knit, a.seed);
    out.h = dome * swell + near_k * fmaxf(t.z, -0.55f * y);
    if (t.z <= -1.0f) { out.cover = 1.0f - loose * near_k; out.c = mix(far_c, far_c * 0.8f, near_k); out.open_f = mix(out.open_f, 0.22f, near_k); return out; }
    float3 dye = c.warp;
    if (c.knit == 5) { const int k_is = angelo_knit_isle(t.col, t.row); if (k_is == 1) { dye = c.weft; } if (k_is == 2) { dye = c.fleck; } }
    AngeloClothSpec own = c; own.odd = odd;
    const AngeloClothYarn yarn = angelo_cloth_spun(own, dye, t.d, t.s, t.r, 0.5f * y, t.row * 97, a.seed, a.px);
    const float deep = clamp((0.94f * y - t.z) / (1.75f * y), 0.0f, 1.0f);
    const float open_v = (1.0f - 0.86f * powf(deep, 1.25f)) * (1.0f - 0.40f * fabsf(t.d * t.d * t.d));
    const float m = sqrtf(1.0f + yarn.lean * yarn.lean);
    out.along = make_float2(t.way.x - yarn.lean * t.way.y, t.way.y + yarn.lean * t.way.x) / m;
    out.c = mix(far_c, yarn.c * drift, near_k); out.h += near_k * yarn.h; out.cover = mix(out.cover, 1.0f, near_k); out.open_f = mix(out.open_f, open_v, near_k); return out;
  }

  /* Woven fabrics */
  const float pw = c.pitch.x; const float pf = c.pitch.y; const float rw = 0.5f * c.yarn.x; const float rf = 0.5f * c.yarn.y;
  const float bow = (rw + rf) * 0.40f; const float aw = bow * c.crimp; const float af = bow * (1.0f - c.crimp);
  const float near_k = angelo_keep(2.0f * fminf(pw, pf), a.px);
  float top = (c.bind == 3) ? 0.86f : ((c.bind == 2) ? 0.80f : 0.5f);
  if (c.crimp > 0.8f) { top = 0.985f; } else if (c.crimp < 0.2f) { top = 0.015f; }
  const float drift = 1.0f + 0.10f * c.hand * angelo_noise(make_float3(a.uv.x * 90.0f, a.uv.y * 7.0f, s)) + 0.10f * c.hand * angelo_noise(make_float3(a.uv.x * 6.0f, a.uv.y * 60.0f, s + 5.0f));
  const float3 far_c = mix(mix(mix(c.weft, c.warp, top), c.fleck, c.odd) * drift, c.fleck, 0.05f * c.nap);
  out.c = far_c; out.cover = 1.0f - 0.012f * c.gaps; out.along = (top > 0.5f) ? make_float2(0.0f, 1.0f) : make_float2(1.0f, 0.0f);
  if (near_k <= 0.0f) { return out; }

  const float u = a.uv.x; const float v = a.uv.y; const float loose = 0.16f * c.hand;
  float z = -1.0f; bool is_warp = false; int n = 0; float d = 0.0f; float r = 0.0f;
  const float j = v / pf - 0.5f; const float jt = 0.5f - 0.5f * cosf(3.14159265f * angelo_fract(j));
  for (int k = -1; k <= 1; k++) {
    const int i = int(floorf(u / pw)) + k;
    const float x = (float(i) + 0.5f + loose * angelo_noise(make_float3(v * 60.0f, float(i) * 5.3f, s))) * pw;
    const float b = mix(angelo_cloth_lift(c.bind, i, int(floorf(j))), angelo_cloth_lift(c.bind, i, int(floorf(j)) + 1), jt);
    const float t = rw * (1.0f + 0.24f * c.hand * angelo_noise(make_float3(v * 38.0f, float(i) * 2.9f, s + 3.0f))) * (1.0f + 0.42f * b * c.crimp);
    const float e = (u - x) / t;
    if (fabsf(e) < 1.0f) { const float h = aw * b + rw * 0.75f * sqrtf(fmaxf(1.0f - e * e, 0.0f)); if (h > z) { z = h; is_warp = true; n = i; d = e; r = t; } }
  }
  const float i_f = u / pw - 0.5f; const float it = 0.5f - 0.5f * cosf(3.14159265f * angelo_fract(i_f));
  for (int k = -1; k <= 1; k++) {
    const int m = int(floorf(v / pf)) + k;
    const float y = (float(m) + 0.5f + loose * angelo_noise(make_float3(u * 60.0f, float(m) * 4.1f, s + 7.0f))) * pf;
    const float b = mix(angelo_cloth_lift(c.bind, int(floorf(i_f)), m), angelo_cloth_lift(c.bind, int(floorf(i_f)) + 1, m), it);
    const float sl = (c.slub > 0.0f) ? c.slub * (1.6f * angelo_ss(0.30f, 0.75f, angelo_noise(make_float3(u * 34.0f, float(m) * 7.31f, s + 21.0f))) - 0.08f) : 0.0f;
    const float t = rf * (1.0f + 0.24f * c.hand * angelo_noise(make_float3(u * 38.0f, float(m) * 3.3f, s + 11.0f))) * (1.0f + sl) * (1.0f - 0.42f * b * (1.0f - c.crimp));
    const float e = (v - y) / t;
    if (fabsf(e) < 1.0f) { const float h = -af * b + rf * 0.75f * sqrtf(fmaxf(1.0f - e * e, 0.0f)); if (h > z) { z = h; is_warp = false; n = m; d = e; r = t; } }
  }
  if (z <= -1.0f) { out.h = -(rw + rf); out.open_f = 0.3f; out.cover = 1.0f - near_k; return out; }
  const float3 dye = is_warp ? c.warp : c.weft; const int id = is_warp ? n : (-1 - n);
  const AngeloClothYarn yarn = angelo_cloth_spun(c, dye, d, is_warp ? v : u, r, is_warp ? rw : rf, id, a.seed, a.px);
  const float crest = fmaxf(aw, af) + 0.75f * fmaxf(rw, rf);
  const float deep = clamp((crest - z) / fmaxf(1.9f * bow + 0.2f * rw, 1e-6f), 0.0f, 1.0f);
  const float open_v = (1.0f - 0.80f * powf(deep, 1.4f)) * (1.0f - 0.35f * d * d * d * d);
  const float l = sqrtf(1.0f + yarn.lean * yarn.lean);
  out.c = mix(far_c, yarn.c, near_k); out.h = near_k * (z + yarn.h); out.open_f = mix(out.open_f, open_v, near_k);
  out.cover = mix(out.cover, 1.0f, near_k); out.along = (is_warp ? make_float2(yarn.lean, 1.0f) : make_float2(1.0f, yarn.lean)) / l;
  return out;
}

ccl_device_inline float3 angelo_pile_field(const float3 q, const float o)
{
  return make_float3(angelo_noise(q + make_float3(o, 0.0f, 0.0f)), angelo_noise(q + make_float3(0.0f, o + 7.0f, 0.0f)), angelo_noise(q + make_float3(0.0f, 0.0f, o + 13.0f)));
}

ccl_device_noinline void svm_node_tex_angelo_cloth(const ccl_private ShaderData *sd,
                                                   const uint32_t path_flag,
                                                   ccl_private float *ccl_restrict stack,
                                                   const ccl_global SVMNodeTexAngeloCloth &ccl_restrict node)
{
  const float3 co = stack_load_float3(stack, node.coordinates);
  const float3 n_in = stack_load(stack, node.normal);
  const float3 tint = stack_load(stack, node.tint);
  const float tint_s = clamp(stack_load(stack, node.tint_strength), 0.0f, 1.0f);
  const float sc = fmaxf(fabsf(stack_load(stack, node.scale)), 1e-4f);
  const float min_fp = fmaxf(stack_load(stack, node.min_footprint), 0.00003f);
  const float3 sp = co * sc;
  const float px = angelo_svm_px(sd, path_flag, sc, min_fp);
  const float3 n_z = (dot(n_in, n_in) > 1e-8f) ? normalize(n_in) : sd->N;
  const float3 n_yup = normalize(angelo_to_yup(n_z));
  const float3 p_yup = angelo_to_yup(sp);
  const uint u_seed = uint(max(int(stack_load(stack, node.seed) + 0.5f), 0)) & 1023u;
  const int fam = clamp(node.cloth_family, 0, 2);
  const uint pr = uint(max(node.cloth_preset, 0));
  const float wear = clamp(stack_load(stack, node.wear), 0.0f, 1.0f);
  const float3 up_ref = (fabsf(n_yup.x) < 0.8f) ? make_float3(1.0f, 0.0f, 0.0f) : make_float3(0.0f, 1.0f, 0.0f);
  const float3 tu = normalize(up_ref - n_yup * dot(up_ref, n_yup));
  const float3 tv = cross(n_yup, tu);

  float3 out_c = make_float3(0.5f, 0.5f, 0.5f);
  float3 out_n = n_z;
  float out_r = 0.85f, out_h = 0.0f, out_m = 0.0f, out_a = 1.0f;
  float3 out_t = normalize(angelo_to_zup(tu));

  if (fam == 1) {
    const AngeloPileSpec cp = angelo_pile_kind(min(pr, 4u));
    const float3 own = float(u_seed) * 0.713f * make_float3(1.0f, 0.37f, 1.7f);
    const float3 hand = angelo_pile_field(p_yup * 8.0f + own, 1.0f);
    const float edge = angelo_ss(-0.22f, 0.26f, angelo_noise(p_yup * 13.0f + hand * 0.45f + own));
    const float3 push = hand * (1.5f * mix(0.35f, 1.0f, edge)) + angelo_pile_field(p_yup * 41.0f + own, 3.0f) * 0.45f;
    float3 way = n_yup + tu * cp.lean + push * cp.crush;
    float tone = 0.93f + 0.14f * angelo_noise(p_yup * 19.0f + own);
    const float k = angelo_keep(cp.pitch * 2.2f, px);
    if (k > 0.0f) {
      const float f = 1.0f / cp.pitch; const float t = angelo_noise(p_yup * (0.62f * f) + own);
      way += angelo_pile_field(p_yup * (0.55f * f) + own, 5.0f) * (0.40f * k);
      tone *= 1.0f + k * (0.42f * t - 0.02f); out_h = 0.16f * k * fminf(cp.high, 2.0f * cp.pitch) * t;
    }
    const float up_d = dot(way, n_yup); if (up_d < 0.35f) { way += n_yup * (0.35f - up_d); }
    way = normalize(way);
    out_c = clamp(mix(make_float3(0.18f, 0.04f, 0.08f), tint, tint_s) * tone, make_float3(0.003f, 0.003f, 0.003f), make_float3(0.98f, 0.98f, 0.98f));
    out_n = normalize(angelo_to_zup(way));
    out_r = clamp(mix(0.82f, 0.32f, cp.gloss * 3.0f), 0.15f, 0.96f);
    out_t = normalize(angelo_to_zup(normalize(way - n_yup * dot(way, n_yup) + tu * 0.05f)));
  }
  else if (fam == 2) {
    const AngeloHideSpec ch = angelo_hide_kind(min(pr, 3u));
    const float3 own = float(u_seed) * 0.713f * make_float3(1.0f, 0.37f, 1.7f);
    const float cloud = angelo_fbm(p_yup * 11.0f + own);
    float tone = 1.0f + 0.16f * ch.cloud * cloud;
    const float kw = angelo_keep(0.004f, px) * ch.wrinkle;
    if (kw > 0.0f) {
      const float bend = angelo_noise(p_yup * 38.0f + own);
      const float v = fabsf(angelo_noise(p_yup * 95.0f + make_float3(1.0f, -1.0f, 0.6f) * (1.3f * bend) + own));
      const float w = kw * angelo_ss(-0.10f, 0.45f, angelo_noise(p_yup * 17.0f + own)) * angelo_ss(0.10f, 0.0f, v);
      out_h -= 0.00016f * w; tone *= 1.0f - 0.20f * w;
    }
    const float k = angelo_keep(ch.pad * 1.6f, px);
    if (k > 0.0f) {
      const float3 q0 = p_yup * (1.0f / ch.pad) + own;
      const float3 q = q0 + 0.55f * make_float3(angelo_noise(q0 * 0.45f), angelo_noise(q0 * 0.45f + make_float3(9.0f, 0.0f, 0.0f)), angelo_noise(q0 * 0.45f + make_float3(0.0f, 9.0f, 0.0f)));
      const float4 ga = angelo_grains(q); const float4 gb = angelo_grains(q * 2.3f + make_float3(5.0f, 1.0f, 3.0f));
      const float crease = 1.0f - angelo_ss(0.0f, 0.34f, ga.x); const float fine = 1.0f - angelo_ss(0.0f, 0.40f, gb.x);
      out_h -= k * ch.deep * (0.75f * crease + 0.30f * fine * (1.0f - crease) - 0.10f * ga.y);
      tone *= 1.0f - k * (0.30f * crease + 0.08f * fine - 0.205f);
    }
    out_r = clamp(mix(ch.rough + 0.10f * (1.0f - k) - 0.05f * cloud, 0.26f, 0.7f * wear), 0.15f, 0.9f);
    out_c = clamp(mix(make_float3(0.24f, 0.13f, 0.07f), tint, tint_s) * tone, make_float3(0.003f, 0.003f, 0.003f), make_float3(0.95f, 0.95f, 0.95f));
  }
  else {
    const AngeloClothSpec cs = angelo_cloth_kind(min(pr, 27u));
    AngeloClothSpot spot;
    spot.uv = make_float2(sp.x, sp.y); spot.px = px; spot.seed = u_seed;
    spot.width = fmaxf(stack_load(stack, node.width), 0.05f); spot.wear = wear; spot.rip = clamp(stack_load(stack, node.rip), 0.0f, 1.0f);
    AngeloClothRaw r0 = angelo_cloth_eval(cs, spot);
    if (spot.wear > 0.0f) {
      const float t = spot.wear * angelo_ss(0.4f, 1.0f, r0.open_f);
      const float grey = (r0.c.x + r0.c.y + r0.c.z) / 3.0f;
      r0.c = mix(r0.c, (r0.c + make_float3(grey + 0.05f, grey + 0.05f, grey + 0.05f)) * 0.62f, 0.6f * t);
      r0.h *= 1.0f - 0.35f * spot.wear;
    }
    if (stack_valid(node.normal_offset)) {
      const float e = fmaxf(0.5f * spot.px, 0.25f * cs.fibre);
      AngeloClothSpot su = spot; su.uv = spot.uv + make_float2(e, 0.0f);
      AngeloClothSpot sv = spot; sv.uv = spot.uv + make_float2(0.0f, e);
      const float hu = (angelo_cloth_eval(cs, su).h - r0.h) / e;
      const float hv = (angelo_cloth_eval(cs, sv).h - r0.h) / e;
      out_n = normalize(angelo_to_zup(normalize(n_yup - tu * hu - tv * hv)));
    }
    out_c = clamp(mix(r0.c, r0.c * tint, tint_s), make_float3(0.003f, 0.003f, 0.003f), make_float3(1.0f, 1.0f, 1.0f));
    out_r = clamp(0.92f - ((cs.sheen < 0.05f) ? (0.25f * (1.0f - cs.nap)) : 0.0f), 0.08f, 1.0f);
    out_h = r0.h; out_m = clamp(r0.metal, 0.0f, 1.0f); out_a = clamp(r0.cover, 0.0f, 1.0f);
    out_t = normalize(angelo_to_zup(normalize(tu * r0.along.x + tv * r0.along.y)));
  }

  if (stack_valid(node.color_offset)) { stack_store_float3(stack, node.color_offset, out_c); }
  if (stack_valid(node.normal_offset)) { stack_store_float3(stack, node.normal_offset, out_n); }
  if (stack_valid(node.roughness_offset)) { stack_store_float(stack, node.roughness_offset, out_r); }
  if (stack_valid(node.height_offset)) { stack_store_float(stack, node.height_offset, out_h); }
  if (stack_valid(node.metallic_offset)) { stack_store_float(stack, node.metallic_offset, out_m); }
  if (stack_valid(node.alpha_offset)) { stack_store_float(stack, node.alpha_offset, out_a); }
  if (stack_valid(node.tangent_offset)) { stack_store_float3(stack, node.tangent_offset, out_t); }
}

CCL_NAMESPACE_END
