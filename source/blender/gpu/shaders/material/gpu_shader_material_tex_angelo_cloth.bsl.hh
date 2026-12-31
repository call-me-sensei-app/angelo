/* SPDX-FileCopyrightText: 2026 Andreas Xirtus (xirtus/Matsynth)
 * SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: MPL-2.0 */

/* Infinite-resolution woven cloth, knitted loops, velvet/plush pile & leather/vinyl hide shader
 * ported from Matsynth cloth.wgsl, knit.wgsl, pile.wgsl, hide.wgsl (commit 8b407c5, MPL-2.0)
 * for Blender 5.3 EEVEE Next BSL. Zero texture bindings. */

#pragma once

#include "gpu_shader_material_tex_angelo_tools.bsl.hh"

struct AngeloClothSpec {
  int bind;
  int draft;
  bool felt;
  int knit;
  float2 pitch;
  float net;
  float silver;
  float pile;
  float wale;
  float slub;
  float torn;
  float2 yarn;
  float crimp;
  float plies;
  float twist;
  float hand;
  float fibre;
  float nap;
  float gaps;
  float3 warp;
  float3 weft;
  float3 fleck;
  float odd;
  float sheen;
  float gloss;
};

struct AngeloClothSpot {
  float2 uv;
  float px;
  uint seed;
  float width;
  float wear;
  float rip;
};

struct AngeloClothRaw {
  float3 c;
  float h;
  float open_f;
  float cover;
  float2 along;
  float metal;
};

struct AngeloClothHair {
  float z;
  float t;
  float2 way;
};

struct AngeloClothYarn {
  float3 c;
  float h;
  float lean;
};

struct AngeloKnitTop {
  float z;
  float d;
  float s;
  float r;
  float2 way;
  int col;
  int row;
};

struct AngeloKnitLayer {
  float dome;
  float2 p;
  float2 turn;
  int way;
  int from_i;
  int to_i;
  int id;
};

struct AngeloPileSpec {
  float high;
  float pitch;
  float lean;
  float crush;
  float stray;
  float thick;
  float gloss;
};

struct AngeloHideSpec {
  float pad;
  float deep;
  float wrinkle;
  float cloud;
  float rough;
};

uint angelo_cloth_rol(uint h, uint k) { return (h << k) | (h >> (32u - k)); }
int angelo_cloth_mod(int a, int n) { return ((a % n) + n) % n; }
int angelo_cloth_div(int a, int n) { return (a - angelo_cloth_mod(a, n)) / n; }

AngeloClothSpec angelo_cloth_kind(uint k)
{
  AngeloClothSpec c;
  c.bind = 0; c.draft = 0; c.felt = false; c.knit = 0;
  c.pitch = float2(0.0005f, 0.0005f); c.net = 0.0f; c.silver = 0.0f; c.pile = 0.0f; c.wale = 0.0f;
  c.slub = 0.0f; c.torn = 0.0f; c.yarn = float2(0.00042f, 0.00042f); c.crimp = 0.5f; c.plies = 1.0f;
  c.twist = 700.0f; c.hand = 0.3f; c.fibre = 0.00002f; c.nap = 0.1f; c.gaps = 0.0f;
  c.warp = float3(0.55f, 0.50f, 0.40f); c.weft = c.warp; c.fleck = c.warp;
  c.odd = 0.0f; c.sheen = 0.10f; c.gloss = 0.0f;

  if (k == 0u) {
    c.draft = 1; c.pitch = float2(0.00165f, 0.0036f); c.yarn = float2(0.0021f, 0.0019f);
    c.crimp = 1.0f; c.plies = 2.0f; c.twist = 150.0f; c.hand = 0.9f; c.fibre = 0.00008f; c.nap = 0.55f; c.gaps = 0.012f;
    c.warp = float3(0.030f, 0.022f, 0.017f); c.weft = float3(0.026f, 0.019f, 0.015f); c.fleck = float3(0.30f, 0.24f, 0.17f); c.odd = 0.07f;
  }
  else if (k == 1u) {
    c.draft = 2; c.pitch = float2(0.0013f, 0.0032f); c.yarn = float2(0.00165f, 0.0015f);
    c.crimp = 1.0f; c.plies = 2.0f; c.twist = 230.0f; c.hand = 0.6f; c.fibre = 0.000032f; c.nap = 0.35f;
    c.warp = float3(0.27f, 0.022f, 0.018f); c.weft = float3(0.05f, 0.035f, 0.028f); c.fleck = float3(0.55f, 0.40f, 0.30f); c.odd = 0.03f; c.sheen = 0.22f;
  }
  else if (k == 2u) {
    c.draft = 3; c.pitch = float2(0.0034f, 0.0012f); c.yarn = float2(0.0015f, 0.0016f);
    c.crimp = 0.0f; c.plies = 2.0f; c.twist = 260.0f; c.hand = 0.6f; c.fibre = 0.00003f; c.nap = 0.3f;
    c.warp = float3(0.45f, 0.38f, 0.27f); c.weft = float3(0.27f, 0.030f, 0.022f); c.fleck = float3(0.5f, 0.36f, 0.27f); c.odd = 0.03f; c.sheen = 0.22f;
  }
  else if (k == 3u) {
    c.pitch = float2(0.00062f, 0.00066f); c.yarn = float2(0.00052f, 0.00054f); c.hand = 0.7f; c.nap = 0.12f;
    c.warp = float3(0.52f, 0.45f, 0.33f); c.weft = float3(0.55f, 0.48f, 0.36f); c.fleck = float3(0.40f, 0.33f, 0.22f); c.odd = 0.05f; c.sheen = 0.05f;
  }
  else if (k == 4u) {
    c.pitch = float2(0.00095f, 0.0011f); c.yarn = float2(0.00098f, 0.00098f); c.plies = 2.0f; c.twist = 420.0f; c.hand = 0.25f;
    c.warp = float3(0.62f, 0.56f, 0.45f); c.weft = float3(0.60f, 0.54f, 0.43f); c.fleck = float3(0.45f, 0.38f, 0.28f); c.odd = 0.02f; c.sheen = 0.06f;
  }
  else if (k == 5u) {
    c.bind = 1; c.pitch = float2(0.0009f, 0.00095f); c.yarn = float2(0.00095f, 0.00095f); c.twist = 480.0f; c.hand = 0.35f; c.fibre = 0.000025f; c.nap = 0.8f;
    c.warp = float3(0.055f, 0.060f, 0.075f); c.weft = float3(0.20f, 0.20f, 0.21f); c.fleck = float3(0.38f, 0.36f, 0.33f); c.odd = 0.06f; c.sheen = 0.30f;
  }
  else if (k == 6u) {
    c.felt = true; c.pitch = float2(0.004f, 0.004f); c.fibre = 0.00003f; c.nap = 1.0f;
    c.warp = float3(0.36f, 0.30f, 0.22f); c.weft = float3(0.22f, 0.17f, 0.12f); c.fleck = float3(0.62f, 0.55f, 0.44f); c.odd = 0.18f; c.sheen = 0.35f;
  }
  else if (k == 7u) {
    c.bind = 2; c.pitch = float2(0.00028f, 0.0004f); c.yarn = float2(0.00031f, 0.00031f); c.twist = 900.0f; c.hand = 0.05f; c.nap = 0.0f;
    c.warp = float3(0.42f, 0.035f, 0.055f); c.weft = float3(0.38f, 0.03f, 0.05f); c.fleck = float3(0.5f, 0.06f, 0.08f); c.sheen = 0.04f; c.gloss = 1.0f;
  }
  else if (k == 8u) {
    c.pitch = float2(0.0024f, 0.0021f); c.yarn = float2(0.0024f, 0.0022f); c.crimp = 0.45f; c.plies = 2.0f; c.twist = 190.0f; c.hand = 0.35f; c.fibre = 0.00003f; c.nap = 0.30f;
    c.warp = float3(0.055f, 0.075f, 0.115f); c.weft = float3(0.16f, 0.20f, 0.27f); c.fleck = float3(0.30f, 0.34f, 0.40f); c.odd = 0.05f; c.sheen = 0.12f;
  }
  else if (k == 9u) {
    c.knit = 1; c.pitch = float2(0.00064f, 0.00050f); c.yarn = float2(0.00031f, 0.00031f); c.twist = 800.0f; c.hand = 0.25f; c.fibre = 0.000016f; c.nap = 0.10f;
    c.warp = float3(0.60f, 0.59f, 0.56f); c.weft = c.warp; c.fleck = c.warp; c.sheen = 0.06f;
  }
  else if (k >= 10u && k <= 13u) {
    c.pitch = float2(0.0046f, 0.0036f); c.yarn = float2(0.0021f, 0.0021f); c.plies = 4.0f; c.twist = 85.0f; c.hand = 0.45f; c.fibre = 0.000026f; c.nap = 0.55f;
    c.warp = float3(0.60f, 0.52f, 0.38f); c.weft = c.warp; c.fleck = float3(0.36f, 0.28f, 0.18f); c.odd = 0.03f; c.sheen = 0.25f;
    if (k == 10u) { c.knit = 1; c.warp = float3(0.115f, 0.175f, 0.20f); c.weft = c.warp; c.fleck = float3(0.42f, 0.42f, 0.38f); }
    else if (k == 11u) { c.knit = 3; }
    else if (k == 12u) { c.knit = 4; }
    else { c.knit = 5; c.warp = float3(0.050f, 0.070f, 0.105f); c.weft = float3(0.62f, 0.55f, 0.42f); c.fleck = float3(0.30f, 0.055f, 0.040f); c.odd = 0.0f; }
  }
  else if (k == 14u) {
    c.knit = 1; c.pitch = float2(0.0092f, 0.0078f); c.yarn = float2(0.0024f, 0.0024f); c.plies = 2.0f; c.twist = 70.0f; c.hand = 0.9f; c.fibre = 0.00003f; c.nap = 2.2f;
    c.warp = float3(0.50f, 0.25f, 0.22f); c.weft = c.warp; c.fleck = float3(0.75f, 0.55f, 0.50f); c.odd = 0.12f; c.sheen = 0.55f;
  }
  else if (k == 15u) {
    c.pitch = float2(0.00118f, 0.00124f); c.yarn = float2(0.00092f, 0.00098f); c.hand = 1.0f; c.slub = 0.45f; c.fibre = 0.00004f; c.nap = 0.35f; c.gaps = 0.35f;
    c.warp = float3(0.42f, 0.335f, 0.20f); c.weft = float3(0.45f, 0.365f, 0.23f); c.fleck = float3(0.24f, 0.175f, 0.09f); c.odd = 0.10f; c.sheen = 0.04f;
  }
  else if (k == 16u) {
    c.pitch = float2(0.00022f, 0.00036f); c.yarn = float2(0.00020f, 0.00034f); c.crimp = 0.55f; c.twist = 90.0f; c.hand = 0.30f; c.slub = 1.0f; c.fibre = 0.000012f; c.nap = 0.0f;
    c.warp = float3(0.52f, 0.10f, 0.13f); c.weft = float3(0.62f, 0.24f, 0.20f); c.fleck = float3(0.7f, 0.3f, 0.3f); c.sheen = 0.03f; c.gloss = 0.85f;
  }
  else if (k == 17u) {
    c.bind = 2; c.pitch = float2(0.00016f, 0.00024f); c.yarn = float2(0.00018f, 0.00018f); c.twist = 60.0f; c.hand = 0.03f; c.fibre = 0.000012f; c.nap = 0.0f;
    c.warp = float3(0.025f, 0.22f, 0.42f); c.weft = float3(0.02f, 0.19f, 0.37f); c.fleck = float3(0.1f, 0.3f, 0.5f); c.sheen = 0.03f; c.gloss = 1.0f;
  }
  else if (k == 18u) {
    c.draft = 4; c.pitch = float2(0.0019f, 0.0021f); c.yarn = float2(0.0019f, 0.0021f); c.plies = 2.0f; c.twist = 150.0f; c.hand = 1.0f; c.slub = 0.45f; c.fibre = 0.000022f; c.nap = 0.7f;
    c.warp = float3(0.24f, 0.03f, 0.09f); c.weft = c.warp; c.fleck = float3(0.75f, 0.52f, 0.30f); c.odd = 0.05f; c.sheen = 0.15f; c.gloss = 0.55f;
  }
  else if (k == 19u) {
    c.pitch = float2(0.00030f, 0.00033f); c.yarn = float2(0.00029f, 0.00031f); c.twist = 500.0f; c.hand = 0.10f; c.fibre = 0.000014f; c.nap = 0.04f;
    c.warp = float3(0.05f, 0.13f, 0.12f); c.weft = c.warp; c.fleck = c.warp; c.sheen = 0.04f; c.gloss = 0.35f;
  }
  else if (k == 20u || k == 21u) {
    c.bind = 3; c.pitch = float2(0.00072f, 0.00105f); c.yarn = float2(0.00078f, 0.00086f); c.crimp = 0.72f; c.twist = 520.0f; c.hand = 0.75f; c.slub = 0.25f; c.nap = 0.12f;
    c.warp = float3(0.030f, 0.055f, 0.125f); c.weft = float3(0.58f, 0.57f, 0.53f); c.fleck = float3(0.30f, 0.38f, 0.48f); c.odd = 0.05f; c.sheen = 0.06f;
    if (k == 21u) { c.torn = 1.0f; c.warp = float3(0.115f, 0.175f, 0.29f); c.weft = float3(0.60f, 0.60f, 0.57f); c.fleck = float3(0.52f, 0.56f, 0.60f); }
  }
  else if (k == 22u) {
    c.pile = 0.0011f; c.wale = 0.0026f; c.fibre = 0.000022f; c.nap = 0.0f;
    c.warp = float3(0.22f, 0.095f, 0.030f); c.weft = float3(0.10f, 0.045f, 0.016f); c.fleck = float3(0.36f, 0.19f, 0.08f); c.odd = 0.04f; c.sheen = 0.55f;
  }
  else if (k == 23u) {
    c.pile = 0.0015f; c.fibre = 0.000014f; c.nap = 0.0f;
    c.warp = float3(0.115f, 0.010f, 0.035f); c.weft = float3(0.05f, 0.004f, 0.015f); c.fleck = float3(0.30f, 0.05f, 0.10f); c.sheen = 0.95f;
  }
  else if (k == 24u) {
    c.pile = 0.0021f; c.hand = 0.9f; c.fibre = 0.000018f; c.nap = 0.0f;
    c.warp = float3(0.035f, 0.115f, 0.125f); c.weft = float3(0.015f, 0.055f, 0.060f); c.fleck = float3(0.12f, 0.30f, 0.32f); c.odd = 0.02f; c.sheen = 0.75f;
  }
  else if (k == 25u) {
    c.net = 0.0085f; c.yarn = float2(0.00055f, 0.00055f); c.plies = 2.0f; c.twist = 900.0f; c.hand = 0.15f; c.nap = 0.0f;
    c.warp = float3(0.014f, 0.013f, 0.015f); c.weft = c.warp; c.fleck = c.warp; c.gloss = 0.10f;
  }
  else {
    c.net = 0.0021f; c.silver = (k >= 27u) ? 2.0f : 1.0f; c.yarn = float2(0.00036f, 0.00036f); c.hand = 0.4f; c.nap = 0.0f;
    c.warp = float3(0.018f, 0.016f, 0.017f); c.weft = c.warp; c.fleck = c.warp;
  }
  return c;
}

AngeloPileSpec angelo_pile_kind(uint k)
{
  AngeloPileSpec p;
  if (k == 0u) { p.high = 0.0015f; p.pitch = 0.00055f; p.lean = 0.30f; p.crush = 0.45f; p.stray = 0.22f; p.thick = 5.0f; p.gloss = 0.150f; }
  else if (k == 1u) { p.high = 0.0032f; p.pitch = 0.0009f; p.lean = 0.38f; p.crush = 0.55f; p.stray = 0.30f; p.thick = 6.0f; p.gloss = 0.120f; }
  else if (k == 2u) { p.high = 0.0012f; p.pitch = 0.0007f; p.lean = 0.25f; p.crush = 0.30f; p.stray = 0.45f; p.thick = 4.0f; p.gloss = 0.050f; }
  else if (k == 3u) { p.high = 0.0070f; p.pitch = 0.0026f; p.lean = 0.32f; p.crush = 0.25f; p.stray = 0.60f; p.thick = 7.0f; p.gloss = 0.040f; }
  else { p.high = 0.0002f; p.pitch = 0.00025f; p.lean = 0.0f; p.crush = 0.0f; p.stray = 0.20f; p.thick = 9.0f; p.gloss = 0.260f; }
  return p;
}

AngeloHideSpec angelo_hide_kind(uint k)
{
  AngeloHideSpec h;
  if (k == 0u) { h.pad = 0.00125f; h.deep = 0.00009f; h.wrinkle = 0.45f; h.cloud = 0.25f; h.rough = 0.42f; }
  else if (k == 1u) { h.pad = 0.0019f; h.deep = 0.00012f; h.wrinkle = 1.0f; h.cloud = 1.0f; h.rough = 0.36f; }
  else if (k == 2u) { h.pad = 0.00095f; h.deep = 0.00007f; h.wrinkle = 0.15f; h.cloud = 0.0f; h.rough = 0.34f; }
  else { h.pad = 0.00060f; h.deep = 0.00003f; h.wrinkle = 0.25f; h.cloud = 0.5f; h.rough = 0.30f; }
  return h;
}

float angelo_cloth_lift(int b, int i, int j)
{
  bool up = (angelo_cloth_mod(i + j, 2) == 0);
  if (b == 1) { up = angelo_cloth_mod(i + j, 4) < 2; }
  if (b == 2) { up = angelo_cloth_mod(i * 2 + j, 5) != 0; }
  if (b == 3) { up = angelo_cloth_mod(i - j, 4) != 0; }
  return up ? 1.0f : -1.0f;
}

AngeloClothHair angelo_cloth_strewn(float2 q, int n, float r, int seed)
{
  float2 c = floor(q);
  AngeloClothHair best;
  best.z = -1.0f; best.t = 0.0f; best.way = float2(1.0f, 0.0f);
  for (int k = 0; k < 9; k++) {
    float2 cell = c + float2(float(k % 3 - 1), float(k / 3 - 1));
    for (int m = 0; m < n; m++) {
      uint h = angelo_hash(int(cell.x), int(cell.y), seed + m);
      float3 a = angelo_three(h);
      float3 b = angelo_three((h * 0x9e3779b1u) ^ (h >> 13u));
      float s = sin(b.x * 6.2831853f);
      float co = cos(b.x * 6.2831853f);
      float2 d = q - cell - a.xy;
      float x = d.x * co + d.y * s;
      float y = d.y * co - d.x * s;
      float k1 = (b.y - 0.5f) * 2.4f;
      float line_f = k1 * (x * x - 0.2f) + 0.05f * sin(x * 9.0f + a.z * 6.2831853f);
      float slope = 2.0f * k1 * x + 0.45f * cos(x * 9.0f + a.z * 6.2831853f);
      float l = sqrt(1.0f + slope * slope);
      float off = abs(y - line_f) / l;
      if (abs(x) < 0.95f && off < r) {
        float z = b.z + 0.10f * sqrt(max(1.0f - (off / r) * (off / r), 0.0f)) - 0.35f * abs(x);
        if (z > best.z) {
          best.z = max(z, 0.0f);
          best.t = a.z;
          best.way = float2(co - s * slope, s + co * slope) / l;
        }
      }
    }
  }
  return best;
}

AngeloClothYarn angelo_cloth_spun(AngeloClothSpec c, float3 dye, float d, float s, float r, float r0, int id, uint seed, float px)
{
  float phi = asin(clamp(d, -1.0f, 1.0f));
  float lot = angelo_unit(angelo_hash(id, int(seed), 311));
  float slow = angelo_noise(float3(s * 23.0f, float(id) * 3.7f, 0.5f));
  float3 col = dye * (1.0f + 0.34f * c.hand * (lot - 0.5f) + 0.20f * c.hand * slow);
  float h = 0.0f;
  float lean = c.twist * r0 * 1.2f;
  if (c.plies > 1.5f) {
    float turns = (phi / 6.2831853f + c.twist * s + lot) * c.plies;
    float q = fract(turns);
    float round_f = sqrt(max(1.0f - (2.0f * q - 1.0f) * (2.0f * q - 1.0f), 0.0f));
    float k = angelo_keep(2.0f * r, px);
    h += k * 0.30f * r * (round_f - 1.0f);
    float ply = angelo_unit(angelo_hash(int(floor(turns)) & 1, id, 17));
    col *= 1.0f + k * (0.24f * (ply - 0.5f) - 0.38f * (1.0f - round_f) * (1.0f - round_f));
    lean = c.twist * 6.2831853f * r0 * 0.55f;
  }
  float across = phi * r0 - lean * s;
  float own = float(id) * 1.37f + float(seed) * 0.31f;
  float kb = angelo_keep(c.fibre * 10.0f, px);
  float kf = angelo_keep(c.fibre * 2.6f, px);
  if (kb > 0.0f) {
    float n = angelo_noise(float3(across / (c.fibre * 5.0f), s / (c.fibre * 90.0f), own));
    h += kb * 1.5f * c.fibre * n;
    col *= 1.0f + 0.42f * kb * n;
  }
  float w = c.fibre * 1.3f;
  float odd = c.odd;
  if (kf > 0.0f) {
    float n = angelo_noise(float3(across / w, s / (c.fibre * 70.0f), own + 9.0f));
    h += kf * 0.9f * c.fibre * n;
    col *= 1.0f + 0.45f * kf * n;
    float pick = angelo_noise(float3(across / (w * 1.5f), s / (c.fibre * 220.0f), own + 31.0f));
    float t = 0.08f - 0.118f * log(max(c.odd, 1e-4f));
    odd = mix(c.odd, angelo_ss(t - 0.06f, t + 0.06f, pick), kf);
  }
  AngeloClothYarn res; res.c = mix(col, c.fleck, odd); res.h = h; res.lean = lean;
  return res;
}

float3 angelo_knit_bend(int k)
{
  float t = float(k) / 16.0f * 6.2831853f;
  float z = cos(2.0f * t);
  return float3(t / 6.2831853f + 0.27f * sin(2.0f * t),
                0.5f - 0.5f * 2.05f * cos(t),
                -0.52f * z * (1.5f - 0.5f * z * z) + 0.48f * cos(t));
}

float angelo_knit_turned(int k, int i, int j)
{
  bool up = true;
  if (k == 2) { up = false; }
  if (k == 3) { up = angelo_cloth_mod(i, 4) < 2; }
  if (k == 4) {
    int c = angelo_cloth_mod(i, 20);
    if (c < 10) { up = false; }
    else if (c != 14 && c != 15) { up = angelo_cloth_mod(i + j, 2) == 0; }
  }
  return up ? 1.0f : -1.0f;
}

int angelo_knit_isle(int i, int j)
{
  int r = angelo_cloth_mod(j, 28);
  int x = abs(angelo_cloth_mod(i, 12) - 6);
  if (r <= 10) {
    int y = abs(r - 5);
    int m = max(x, y);
    int n = min(x, y);
    if (m <= 5 && n >= 1 && m - n <= 2 && m + n > 2) { return 1; }
    return (x == 6 && y < 2) ? 2 : 0;
  }
  if (r == 12 || r == 26) { return 2; }
  if (r == 14 || r == 24) { return (angelo_cloth_mod(i, 4) == 2) ? 1 : 0; }
  if (r >= 16 && r <= 22) {
    int z = abs(angelo_cloth_mod(i, 6) - 3);
    int y = r - 17;
    if (y == z || y == z + 1) { return 1; }
    return (y == z + 2) ? 2 : 0;
  }
  return 0;
}

AngeloKnitTop angelo_knit_loops(AngeloClothSpec c, float2 p, int turn, int from_i, int to_i, uint seed)
{
  float w = c.pitch.x;
  float h = c.pitch.y;
  float yarn = 0.5f * c.yarn.x;
  AngeloKnitTop best;
  best.z = -1.0f; best.d = 0.0f; best.s = 0.0f; best.r = yarn; best.way = float2(0.0f, 1.0f); best.col = 0; best.row = 0;
  int i0 = int(floor(p.x));
  int j0 = int(floor(p.y));
  for (int dj = -1; dj <= 1; dj++) {
    int j = j0 + dj;
    for (int di = -1; di <= 1; di++) {
      int i = i0 + di;
      if (i < from_i || i >= to_i) { continue; }
      uint own = angelo_hash(i, j, 911 + int(seed));
      float slack = c.hand * (angelo_unit(own) - 0.5f);
      float twisted = c.hand * (angelo_unit(angelo_cloth_rol(own, 21u)) - 0.5f);
      float2 q = float2((p.x - float(i)) * w, (p.y - float(j) - 0.10f * c.hand * (angelo_unit(angelo_cloth_rol(own, 11u)) - 0.5f)) * h);
      float reach = 1.25f * yarn;
      if (q.x < -reach || q.x > w + reach) { continue; }
      float own_way = angelo_knit_turned(turn, i, j);
      float left_way = 0.5f * (own_way + angelo_knit_turned(turn, i - 1, j));
      float right_way = 0.5f * (own_way + angelo_knit_turned(turn, i + 1, j));
      float run = 0.0f;
      float3 a_pt = float3(0.0f);
      AngeloKnitTop near_t;
      near_t.z = 0.0f; near_t.d = 9.0f; near_t.s = 0.0f; near_t.r = yarn; near_t.way = float2(0.0f, 1.0f); near_t.col = i; near_t.row = j;
      for (int k = 0; k <= 16; k++) {
        float3 b_pt = angelo_knit_bend(k);
        float t = float(k) / 16.0f;
        float e = angelo_ss(0.0f, 0.14f, t) * angelo_ss(0.0f, 0.14f, 1.0f - t);
        float way = mix((t > 0.5f) ? right_way : left_way, own_way, e);
        b_pt = float3((b_pt.x + 0.10f * slack * sin(2.0f * t * 6.2831853f)) * w,
                      b_pt.y * h,
                      (b_pt.z * way + 0.16f * twisted * sin(t * 6.2831853f)) * 2.0f * yarn);
        if (k > 0) {
          float2 g = b_pt.xy - a_pt.xy;
          float l2 = max(dot(g, g), 1e-12f);
          float2 o = q - a_pt.xy;
          float f = clamp(dot(o, g) / l2, 0.0f, 1.0f);
          float l = sqrt(l2);
          float long_d = sqrt(l2 + (b_pt.z - a_pt.z) * (b_pt.z - a_pt.z));
          float far_d = length(o - g * f);
          float ph = (t - (1.0f - f) / 16.0f) * 6.2831853f;
          float r = yarn * (1.0f + 0.20f * slack) * (0.90f + 0.22f * sin(ph) * sin(ph)) * (1.0f - 0.13f * cos(ph));
          if (far_d / r < abs(near_t.d)) {
            float left_s = (g.x * o.y - g.y * o.x > 0.0f) ? -1.0f : 1.0f;
            near_t.z = mix(a_pt.z, b_pt.z, f);
            near_t.d = left_s * far_d / r;
            near_t.s = run + f * long_d;
            near_t.r = r;
            near_t.way = g / l;
          }
          run += long_d;
          if ((k + 2) % 4 == 0 || k == 16) {
            if (abs(near_t.d) < 1.0f) {
              near_t.z += 0.80f * near_t.r * sqrt(max(1.0f - near_t.d * near_t.d, 0.0f));
              if (near_t.z > best.z) { best = near_t; }
            }
            near_t.d = 9.0f;
          }
        }
        a_pt = b_pt;
      }
      if (best.col == i && best.row == j && best.z > -1.0f) {
        best.s += float(angelo_cloth_mod(i, 64)) * run;
      }
    }
  }
  return best;
}

AngeloClothRaw angelo_cloth_eval(AngeloClothSpec c, AngeloClothSpot a)
{
  float s = float(a.seed) * 0.713f;
  AngeloClothRaw res;
  res.c = c.warp; res.h = 0.0f; res.open_f = 0.80f; res.cover = 1.0f; res.along = float2(0.0f, 1.0f); res.metal = 0.0f;

  if (c.felt) {
    float u = a.uv.x; float v = a.uv.y;
    float3 w = float3(u * 55.0f, v * 55.0f, s);
    float3 q = float3(u * 28.0f + 0.9f * angelo_noise(w), v * 28.0f + 0.9f * angelo_noise(w + float3(5.0f, 9.0f, 0.0f)), s + 2.0f);
    float cloud = angelo_ss(-0.55f, 0.65f, angelo_fbm(q));
    float lump = angelo_noise(float3(u * 260.0f, v * 260.0f, s + 4.0f)) * angelo_keep(0.004f, a.px);
    float lay = 0.00040f * angelo_noise(float3(u * 90.0f, v * 90.0f, s + 6.0f)) + 0.00026f * lump;
    float3 base = mix(c.weft, c.warp, cloud);
    res.c = mix(base, c.fleck, c.odd * 0.6f); res.h = lay; res.open_f = 0.88f; res.along = float2(0.7071f, 0.7071f);
    float k = angelo_keep(c.fibre * 5.0f, a.px);
    float kb = angelo_keep(c.fibre * 22.0f, a.px);
    if (kb > 0.0f) {
      float n = angelo_noise(float3(q.xy * 60.0f, s + 8.0f)) + 0.6f * angelo_noise(float3(u * 2900.0f, v * 2900.0f, s));
      res.c *= 1.0f + 0.16f * kb * n; res.h += 0.00006f * kb * n;
    }
    if (k > 0.0f) {
      AngeloClothHair f = angelo_cloth_strewn(float2(u / (c.pitch.x * 0.55f) + s, v / (c.pitch.x * 0.55f) - s), 7, 0.75f * c.fibre / (c.pitch.x * 0.55f), 1013);
      if (f.z >= 0.0f) {
        res.c = mix(res.c, (f.t < c.odd) ? c.fleck : base * (0.8f + 0.5f * f.t), k);
        res.h += k * c.fibre * (1.6f + 2.4f * f.z);
        res.along = f.way;
      }
    }
    return res;
  }

  if (c.net > 0.0f) {
    float w = c.net;
    float pull = 0.07f * w * c.hand;
    float2 p = a.uv + pull * float2(angelo_noise(float3(a.uv / w * 0.8f, s)), angelo_noise(float3(a.uv / w * 0.8f, s + 4.0f)));
    float row = w * sqrt(0.75f);
    float l0 = 9.0f; float l1 = 9.0f;
    float2 a0 = float2(0.0f); float2 a1 = float2(0.0f);
    int2 cell = int2(0);
    int j0 = int(round(p.y / row));
    for (int j = j0 - 1; j <= j0 + 1; j++) {
      float o = 0.5f * float(j & 1);
      int i0 = int(floor(p.x / w - o));
      for (int i = i0; i <= i0 + 1; i++) {
        float2 d = p - float2((float(i) + o) * w, float(j) * row);
        float l = length(d);
        if (l < l0) { l1 = l0; a1 = a0; l0 = l; a0 = d; cell = int2(i, j); }
        else if (l < l1) { l1 = l; a1 = d; }
      }
    }
    float2 g = a0 - a1;
    float2 e = g / max(length(g), 1e-9f);
    float off = -0.5f * dot(a0 + a1, e);
    float run = a0.y * e.x - a0.x * e.y;
    float r = 0.5f * c.yarn.x;
    float near_k = angelo_keep(4.0f * r, a.px);
    res.cover = min(4.0f * r / w, 0.9f);
    float knot = angelo_ss(0.42f, 0.62f, abs(run) / (0.577f * w));
    float t = abs(off) / (r * (1.0f + 0.9f * knot));
    if (near_k > 0.0f) {
      res.cover = mix(res.cover, angelo_ss(1.0f + a.px / r, 1.0f - 0.5f * a.px / r, t), near_k);
      if (t < 1.0f) {
        int id = cell.x * 31 + cell.y;
        AngeloClothYarn y = angelo_cloth_spun(c, c.warp, clamp(off / r, -1.0f, 1.0f), run, r, r, id, a.seed, a.px);
        res.c = mix(res.c, y.c, near_k);
        res.h = near_k * (r * sqrt(max(1.0f - t * t, 0.0f)) * (1.0f + 0.6f * knot) + y.h);
        res.open_f = 0.95f - 0.35f * t * t * t;
        res.along = float2(-e.y - y.lean * e.x, e.x - y.lean * e.y) / sqrt(1.0f + y.lean * y.lean);
      }
    }
    if (c.silver > 0.0f) {
      uint h = angelo_hash(cell.x, cell.y, 6100 + int(a.seed));
      bool club = (c.silver > 1.5f);
      bool on = ((angelo_cloth_mod(cell.x + cell.y, 2) == 0) != club) && angelo_unit(angelo_cloth_rol(h, 5u)) > 0.02f;
      float3 silver_c = float3(0.88f, 0.85f, 0.78f);
      float k = angelo_keep(1.6f * w, a.px);
      if (on && k > 0.0f) {
        float m = (abs(a0.x) * 1.02f + abs(a0.y) * 0.92f) / (0.62f * w);
        float here = angelo_ss(1.0f + 0.5f * a.px / w, 0.92f - 0.5f * a.px / w, m);
        res.metal = here * k;
        res.c = mix(res.c, silver_c * (0.80f + 0.20f * angelo_unit(angelo_cloth_rol(h, 23u))), res.metal);
        res.h = mix(res.h, c.yarn.x - 0.05f * w * m * m * m * m, res.metal);
        res.cover = max(res.cover, res.metal);
      }
      float far_m = (1.0f - k) * (club ? 0.70f : 0.40f);
      res.metal = max(res.metal, far_m);
      res.c = mix(res.c, silver_c * 0.85f, far_m);
      res.cover = res.cover + (1.0f - res.cover) * far_m;
    }
    return res;
  }

  if (c.pile > 0.0f) {
    float u = a.uv.x; float v = a.uv.y;
    float tip = 1.0f; float lean = 0.0f;
    float near_k = angelo_keep(max(c.wale, 0.001f), a.px);
    if (c.wale > 0.0f) {
      float x = u / c.wale + 0.035f * angelo_noise(float3(u / c.wale, v * 90.0f, s));
      float d = (x - floor(x) - 0.5f) * 2.0f;
      float e = max(abs(d) + 0.05f * angelo_noise(float3(u * 5000.0f, v * 3200.0f, s + 2.0f)), 0.0f);
      tip = mix(0.72f, sqrt(max(1.0f - pow(e / 0.90f, 3.2f), 0.0f)), near_k);
      lean = d * near_k;
    }
    float stroke = angelo_noise(float3(u * 16.0f, v * 11.0f, s)) + 0.5f * angelo_noise(float3(u * 47.0f, v * 31.0f, s + 3.0f));
    float tuft = c.fibre * 18.0f;
    float k = angelo_keep(2.0f * tuft, a.px);
    float kf = angelo_keep(4.0f * c.fibre, a.px);
    float clump = angelo_noise(float3(u / tuft, v / tuft * 0.75f, s + 5.0f)) + 0.5f * angelo_noise(float3(u / tuft * 2.3f, v / tuft * 2.0f, s + 6.0f));
    float grain = angelo_noise(float3(u / (c.fibre * 1.8f), v / (c.fibre * 3.0f), s + 7.0f));
    float up = clamp(0.62f + 0.30f * k * clump + 0.26f * kf * grain, 0.0f, 1.0f);
    float base = angelo_ss(0.0f, 0.35f, tip);
    float3 body = mix(c.weft, c.warp, min(up * 1.35f, 1.0f));
    float odd_f = (grain * kf > 0.42f) ? 0.5f : 0.0f;
    res.c = mix(c.weft * 0.9f, mix(body, c.fleck, odd_f * 0.35f + 0.10f * c.hand * max(stroke, 0.0f)), base);
    res.h = c.pile * (0.85f * tip * near_k + 0.10f * k * clump * tip + 0.05f * kf * grain) + 0.00008f * stroke;
    res.open_f = mix(0.18f, 0.58f + 0.40f * up, pow(max(base, 1e-4f), 0.7f)) * (1.0f + 0.10f * c.hand * stroke);
    res.along = normalize(float2(0.6f * lean + 0.8f * stroke, 1.0f));
    return res;
  }

  if (c.knit > 0) {
    float y = c.yarn.x;
    float near_k = angelo_keep(1.5f * c.pitch.y, a.px);
    float swell = angelo_keep(6.0f * c.pitch.x, a.px);
    float drift = 1.0f + 0.09f * c.hand * angelo_noise(float3(a.uv.x * 7.0f, a.uv.y * 60.0f, s)) +
                  0.06f * c.hand * angelo_noise(float3(a.uv.x * 30.0f, a.uv.y * 30.0f, s + 5.0f));
    float odd = (c.knit == 5) ? 0.0f : c.odd;
    float3 mean = (c.knit == 5) ? (c.warp * 0.580357f + c.weft * 0.303571f + c.fleck * 0.116071f) : c.warp;
    float3 far_c = mix(mean, c.fleck, odd) * drift;
    float loose = angelo_ss(0.40f, 0.33f, c.yarn.x / c.pitch.x);
    res.c = far_c; res.cover = 1.0f - 0.14f * loose; res.open_f = 0.78f;
    float x = a.uv.x / c.pitch.x;
    float v = a.uv.y / c.pitch.y;
    float dome = 0.0f;
    float2 kp = float2(x, v);
    if (c.knit == 3) {
      float q = 1.57079633f * (x - 1.0f);
      dome = 0.62f * y * cos(q);
      kp.x = x - 0.21f * sin(q);
    }
    else if (c.knit == 4) {
      float col = x - floor(x / 20.0f) * 20.0f;
      float moss = angelo_ss(9.5f, 10.5f, col) * angelo_ss(0.0f, 0.8f, 20.0f - col);
      float e = (col - 15.0f) / 1.35f;
      dome = y * (0.35f * moss + 0.35f * sqrt(max(1.0f - e * e, 0.0f)));
    }
    if (near_k <= 0.0f) { res.h = dome * swell; return res; }
    AngeloKnitTop t = angelo_knit_loops(c, kp, c.knit, -1000000, 1000000, a.seed);
    res.h = dome * swell + near_k * max(t.z, -0.55f * y);
    if (t.z <= -1.0f) {
      res.cover = 1.0f - loose * near_k;
      res.c = mix(far_c, far_c * 0.8f, near_k);
      res.open_f = mix(res.open_f, 0.22f, near_k);
      return res;
    }
    float3 dye = c.warp;
    if (c.knit == 5) {
      int k_is = angelo_knit_isle(t.col, t.row);
      if (k_is == 1) { dye = c.weft; }
      if (k_is == 2) { dye = c.fleck; }
    }
    AngeloClothSpec own = c; own.odd = odd;
    AngeloClothYarn yarn = angelo_cloth_spun(own, dye, t.d, t.s, t.r, 0.5f * y, t.row * 97, a.seed, a.px);
    float deep = clamp((0.94f * y - t.z) / (1.75f * y), 0.0f, 1.0f);
    float open_v = (1.0f - 0.86f * pow(deep, 1.25f)) * (1.0f - 0.40f * abs(t.d * t.d * t.d));
    float m = sqrt(1.0f + yarn.lean * yarn.lean);
    res.along = float2(t.way.x - yarn.lean * t.way.y, t.way.y + yarn.lean * t.way.x) / m;
    res.c = mix(far_c, yarn.c * drift, near_k);
    res.h += near_k * yarn.h;
    res.cover = mix(res.cover, 1.0f, near_k);
    res.open_f = mix(res.open_f, open_v, near_k);
    return res;
  }

  /* Woven fabrics (plain, twill, satin, jean denim, hemp, silk, sadu, kilim, tent). */
  float pw = c.pitch.x; float pf = c.pitch.y;
  float rw = 0.5f * c.yarn.x; float rf = 0.5f * c.yarn.y;
  float bow = (rw + rf) * 0.40f;
  float aw = bow * c.crimp; float af = bow * (1.0f - c.crimp);
  float near_k = angelo_keep(2.0f * min(pw, pf), a.px);
  float top = (c.bind == 3) ? 0.86f : ((c.bind == 2) ? 0.80f : 0.5f);
  if (c.crimp > 0.8f) { top = 0.985f; } else if (c.crimp < 0.2f) { top = 0.015f; }
  float drift = 1.0f + 0.10f * c.hand * angelo_noise(float3(a.uv.x * 90.0f, a.uv.y * 7.0f, s)) +
                0.10f * c.hand * angelo_noise(float3(a.uv.x * 6.0f, a.uv.y * 60.0f, s + 5.0f));
  float3 far_c = mix(mix(mix(c.weft, c.warp, top), c.fleck, c.odd) * drift, c.fleck, 0.05f * c.nap);
  res.c = far_c; res.cover = 1.0f - 0.012f * c.gaps; res.along = (top > 0.5f) ? float2(0.0f, 1.0f) : float2(1.0f, 0.0f);
  if (near_k <= 0.0f) { return res; }

  float u = a.uv.x; float v = a.uv.y;
  float loose = 0.16f * c.hand;
  float z = -1.0f; bool is_warp = false; int n = 0; float d = 0.0f; float r = 0.0f;
  float j = v / pf - 0.5f;
  float jt = 0.5f - 0.5f * cos(3.14159265f * fract(j));
  for (int k = -1; k <= 1; k++) {
    int i = int(floor(u / pw)) + k;
    float x = (float(i) + 0.5f + loose * angelo_noise(float3(v * 60.0f, float(i) * 5.3f, s))) * pw;
    float b = mix(angelo_cloth_lift(c.bind, i, int(floor(j))), angelo_cloth_lift(c.bind, i, int(floor(j)) + 1), jt);
    float t = rw * (1.0f + 0.24f * c.hand * angelo_noise(float3(v * 38.0f, float(i) * 2.9f, s + 3.0f))) * (1.0f + 0.42f * b * c.crimp);
    float e = (u - x) / t;
    if (abs(e) < 1.0f) {
      float h = aw * b + rw * 0.75f * sqrt(max(1.0f - e * e, 0.0f));
      if (h > z) { z = h; is_warp = true; n = i; d = e; r = t; }
    }
  }
  float i_f = u / pw - 0.5f;
  float it = 0.5f - 0.5f * cos(3.14159265f * fract(i_f));
  for (int k = -1; k <= 1; k++) {
    int m = int(floor(v / pf)) + k;
    float y = (float(m) + 0.5f + loose * angelo_noise(float3(u * 60.0f, float(m) * 4.1f, s + 7.0f))) * pf;
    float b = mix(angelo_cloth_lift(c.bind, int(floor(i_f)), m), angelo_cloth_lift(c.bind, int(floor(i_f)) + 1, m), it);
    float sl = (c.slub > 0.0f) ? c.slub * (1.6f * angelo_ss(0.30f, 0.75f, angelo_noise(float3(u * 34.0f, float(m) * 7.31f, s + 21.0f))) - 0.08f) : 0.0f;
    float t = rf * (1.0f + 0.24f * c.hand * angelo_noise(float3(u * 38.0f, float(m) * 3.3f, s + 11.0f))) * (1.0f + sl) * (1.0f - 0.42f * b * (1.0f - c.crimp));
    float e = (v - y) / t;
    if (abs(e) < 1.0f) {
      float h = -af * b + rf * 0.75f * sqrt(max(1.0f - e * e, 0.0f));
      if (h > z) { z = h; is_warp = false; n = m; d = e; r = t; }
    }
  }
  if (z <= -1.0f) {
    res.h = -(rw + rf); res.open_f = 0.3f; res.cover = 1.0f - near_k;
    return res;
  }
  float3 dye = is_warp ? c.warp : c.weft;
  int id = is_warp ? n : (-1 - n);
  AngeloClothYarn yarn = angelo_cloth_spun(c, dye, d, is_warp ? v : u, r, is_warp ? rw : rf, id, a.seed, a.px);
  float crest = max(aw, af) + 0.75f * max(rw, rf);
  float deep = clamp((crest - z) / max(1.9f * bow + 0.2f * rw, 1e-6f), 0.0f, 1.0f);
  float open_v = (1.0f - 0.80f * pow(deep, 1.4f)) * (1.0f - 0.35f * d * d * d * d);
  float l = sqrt(1.0f + yarn.lean * yarn.lean);
  res.c = mix(far_c, yarn.c, near_k);
  res.h = near_k * (z + yarn.h);
  res.open_f = mix(res.open_f, open_v, near_k);
  res.cover = mix(res.cover, 1.0f, near_k);
  res.along = (is_warp ? float2(yarn.lean, 1.0f) : float2(1.0f, yarn.lean)) / l;
  return res;
}

float3 angelo_pile_field(float3 q, float o)
{
  return float3(angelo_noise(q + float3(o, 0.0f, 0.0f)),
                angelo_noise(q + float3(0.0f, o + 7.0f, 0.0f)),
                angelo_noise(q + float3(0.0f, 0.0f, o + 13.0f)));
}

[[node]]
void node_tex_angelo_cloth(float3 coordinates,
                           float3 normal_in,
                           float4 tint,
                           float tint_strength,
                           float scale,
                           float seed,
                           float width,
                           float wear,
                           float rip,
                           float min_footprint,
                           float cloth_family,
                           float cloth_preset,
                           [[resource_table]] KernelGlobals &kg,
                           const ShadingData &sd,
                           float4 &out_color,
                           float3 &out_normal,
                           float &out_roughness,
                           float &out_height,
                           float &out_metallic,
                           float &out_alpha,
                           float3 &out_tangent)
{
  float sc = max(abs(scale), 1e-4f);
  float3 sp = coordinates * sc;
  float px = angelo_px_footprint(sp, max(min_footprint, 0.00003f), kg);
  float3 n_z = (dot(normal_in, normal_in) > 1e-8f) ? normalize(normal_in) : normalize(sd.N);
  float3 n_yup = normalize(angelo_to_yup(n_z));
  float3 p_yup = angelo_to_yup(sp);
  uint u_seed = uint(max(int(seed + 0.5f), 0)) & 1023u;
  int fam = clamp(int(cloth_family + 0.5f), 0, 2);
  uint pr = uint(max(int(cloth_preset + 0.5f), 0));
  float3 up_ref = (abs(n_yup.x) < 0.8f) ? float3(1.0f, 0.0f, 0.0f) : float3(0.0f, 1.0f, 0.0f);
  float3 tu = normalize(up_ref - n_yup * dot(up_ref, n_yup));
  float3 tv = cross(n_yup, tu);

  if (fam == 1) {
    /* Pile family (5 Matsynth piles: silk velvet, mohair plush, velour, carpet, silk thread). */
    AngeloPileSpec cp = angelo_pile_kind(min(pr, 4u));
    float3 own = float(u_seed) * 0.713f * float3(1.0f, 0.37f, 1.7f);
    float3 hand = angelo_pile_field(p_yup * 8.0f + own, 1.0f);
    float edge = angelo_ss(-0.22f, 0.26f, angelo_noise(p_yup * 13.0f + hand * 0.45f + own));
    float3 push = hand * (1.5f * mix(0.35f, 1.0f, edge)) + angelo_pile_field(p_yup * 41.0f + own, 3.0f) * 0.45f;
    float3 way = n_yup + tu * cp.lean + push * cp.crush;
    float tone = 0.93f + 0.14f * angelo_noise(p_yup * 19.0f + own);
    float height = 0.0f;
    float k = angelo_keep(cp.pitch * 2.2f, px);
    if (k > 0.0f) {
      float f = 1.0f / cp.pitch;
      float t = angelo_noise(p_yup * (0.62f * f) + own);
      way += angelo_pile_field(p_yup * (0.55f * f) + own, 5.0f) * (0.40f * k);
      tone *= 1.0f + k * (0.42f * t - 0.02f);
      height = 0.16f * k * min(cp.high, 2.0f * cp.pitch) * t;
    }
    float up_d = dot(way, n_yup);
    if (up_d < 0.35f) { way += n_yup * (0.35f - up_d); }
    way = normalize(way);
    float3 base_c = mix(float3(0.18f, 0.04f, 0.08f), tint.xyz, clamp(tint_strength, 0.0f, 1.0f));
    out_color = float4(clamp(base_c * tone, float3(0.003f), float3(0.98f)), 1.0f);
    out_normal = normalize(angelo_to_zup(way));
    out_roughness = clamp(mix(0.82f, 0.32f, cp.gloss * 3.0f), 0.15f, 0.96f);
    out_height = height;
    out_metallic = 0.0f;
    out_alpha = 1.0f;
    out_tangent = normalize(angelo_to_zup(normalize(way - n_yup * dot(way, n_yup) + tu * 0.05f)));
    return;
  }

  if (fam == 2) {
    /* Hide family (4 Matsynth hides: seat leather, old leather, vinyl, smooth calf). */
    AngeloHideSpec ch = angelo_hide_kind(min(pr, 3u));
    float3 own = float(u_seed) * 0.713f * float3(1.0f, 0.37f, 1.7f);
    float cloud = angelo_fbm(p_yup * 11.0f + own);
    float tone = 1.0f + 0.16f * ch.cloud * cloud;
    float height = 0.0f;
    float kw = angelo_keep(0.004f, px) * ch.wrinkle;
    if (kw > 0.0f) {
      float bend = angelo_noise(p_yup * 38.0f + own);
      float v = abs(angelo_noise(p_yup * 95.0f + float3(1.0f, -1.0f, 0.6f) * (1.3f * bend) + own));
      float here = angelo_ss(-0.10f, 0.45f, angelo_noise(p_yup * 17.0f + own));
      float w = kw * here * angelo_ss(0.10f, 0.0f, v);
      height -= 0.00016f * w;
      tone *= 1.0f - 0.20f * w;
    }
    float k = angelo_keep(ch.pad * 1.6f, px);
    if (k > 0.0f) {
      float3 q0 = p_yup * (1.0f / ch.pad) + own;
      float3 q = q0 + 0.55f * float3(angelo_noise(q0 * 0.45f), angelo_noise(q0 * 0.45f + float3(9.0f, 0.0f, 0.0f)),
                                     angelo_noise(q0 * 0.45f + float3(0.0f, 9.0f, 0.0f)));
      float4 ga = angelo_grains(q);
      float4 gb = angelo_grains(q * 2.3f + float3(5.0f, 1.0f, 3.0f));
      float crease = 1.0f - angelo_ss(0.0f, 0.34f, ga.x);
      float fine = 1.0f - angelo_ss(0.0f, 0.40f, gb.x);
      float d = 0.75f * crease + 0.30f * fine * (1.0f - crease) - 0.10f * ga.y;
      height -= k * ch.deep * d;
      tone *= 1.0f - k * (0.30f * crease + 0.08f * fine - 0.205f);
    }
    float rough = clamp(mix(ch.rough + 0.10f * (1.0f - k) - 0.05f * cloud, 0.26f, 0.7f * clamp(wear, 0.0f, 1.0f)), 0.15f, 0.9f);
    float3 base_c = mix(float3(0.24f, 0.13f, 0.07f), tint.xyz, clamp(tint_strength, 0.0f, 1.0f));
    out_color = float4(clamp(base_c * tone, float3(0.003f), float3(0.95f)), 1.0f);
    out_normal = n_z;
    out_roughness = rough;
    out_height = height;
    out_metallic = 0.0f;
    out_alpha = 1.0f;
    out_tangent = normalize(angelo_to_zup(tu));
    return;
  }

  /* Woven & Knitted Cloth family (all 28 Matsynth cloths/knits). */
  AngeloClothSpec cs = angelo_cloth_kind(min(pr, 27u));
  AngeloClothSpot spot;
  spot.uv = sp.xy;
  spot.px = px;
  spot.seed = u_seed;
  spot.width = max(width, 0.05f);
  spot.wear = clamp(wear, 0.0f, 1.0f);
  spot.rip = clamp(rip, 0.0f, 1.0f);

  AngeloClothRaw r0 = angelo_cloth_eval(cs, spot);
  if (spot.wear > 0.0f) {
    float t = spot.wear * angelo_ss(0.4f, 1.0f, r0.open_f);
    float grey = (r0.c.x + r0.c.y + r0.c.z) / 3.0f;
    r0.c = mix(r0.c, (r0.c + float3(grey + 0.05f)) * 0.62f, 0.6f * t);
    r0.h *= 1.0f - 0.35f * spot.wear;
  }
  float e = max(0.5f * spot.px, 0.25f * cs.fibre);
  AngeloClothSpot su = spot; su.uv = spot.uv + float2(e, 0.0f);
  AngeloClothSpot sv = spot; sv.uv = spot.uv + float2(0.0f, e);
  float hu = (angelo_cloth_eval(cs, su).h - r0.h) / e;
  float hv = (angelo_cloth_eval(cs, sv).h - r0.h) / e;
  float3 n_out_yup = normalize(n_yup - tu * hu - tv * hv);
  float3 final_c = mix(r0.c, r0.c * tint.xyz, clamp(tint_strength, 0.0f, 1.0f));
  float rough = 0.92f - ((cs.sheen < 0.05f) ? (0.25f * (1.0f - cs.nap)) : 0.0f);

  out_color = float4(clamp(final_c, float3(0.003f), float3(1.0f)), 1.0f);
  out_normal = normalize(angelo_to_zup(n_out_yup));
  out_roughness = clamp(rough, 0.08f, 1.0f);
  out_height = r0.h;
  out_metallic = clamp(r0.metal, 0.0f, 1.0f);
  out_alpha = clamp(r0.cover, 0.0f, 1.0f);
  out_tangent = normalize(angelo_to_zup(normalize(tu * r0.along.x + tv * r0.along.y)));
}
