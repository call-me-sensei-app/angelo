/* SPDX-FileCopyrightText: 2026 Andreas Xirtus (xirtus/Matsynth)
 * SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: MPL-2.0 */

/* Shared infinite-resolution procedural PBR primitives ported from Matsynth tools.wgsl
 * (commit 8b407c5, MPL-2.0) for Cycles SVM (CPU, Metal, CUDA, HIP, oneAPI). Zero bindings. */

#pragma once

#include "kernel/svm/node_types.h"
#include "kernel/svm/util.h"

CCL_NAMESPACE_BEGIN

struct AngeloSolidRaw {
  float3 c;
  float r;
  float h;
};

ccl_device_inline float angelo_fract(const float x)
{
  return x - floorf(x);
}

ccl_device_inline float3 angelo_fract3(const float3 v)
{
  return make_float3(angelo_fract(v.x), angelo_fract(v.y), angelo_fract(v.z));
}

ccl_device_inline float3 angelo_floor3(const float3 v)
{
  return make_float3(floorf(v.x), floorf(v.y), floorf(v.z));
}

ccl_device_inline float2 angelo_floor2(const float2 v)
{
  return make_float2(floorf(v.x), floorf(v.y));
}

ccl_device_inline float3 angelo_abs3(const float3 v)
{
  return make_float3(fabsf(v.x), fabsf(v.y), fabsf(v.z));
}

ccl_device_inline float3 angelo_min3(const float3 a, const float3 b)
{
  return make_float3(fminf(a.x, b.x), fminf(a.y, b.y), fminf(a.z, b.z));
}

ccl_device_inline float3 angelo_max3(const float3 a, const float3 b)
{
  return make_float3(fmaxf(a.x, b.x), fmaxf(a.y, b.y), fmaxf(a.z, b.z));
}

ccl_device_inline float3 angelo_pow3(const float3 v, const float3 e)
{
  const float3 s = angelo_max3(v, make_float3(0.0f, 0.0f, 0.0f));
  return make_float3(powf(s.x, e.x), powf(s.y, e.y), powf(s.z, e.z));
}

ccl_device_inline float angelo_ss(const float a, const float b, const float x)
{
  const float t = clamp((x - a) / (b - a), 0.0f, 1.0f);
  return t * t * (3.0f - 2.0f * t);
}

ccl_device_inline uint angelo_hash(const int x, const int y, const int z)
{
  uint h = uint(x) * 0x8da6b343u + uint(y) * 0xd8163841u + uint(z) * 0xcb1ab31fu;
  h ^= h >> 15u;
  h *= 0x2c1b3c6du;
  h ^= h >> 12u;
  h *= 0x297a2d39u;
  return h ^ (h >> 15u);
}

ccl_device_inline float angelo_unit(const uint h)
{
  return float(h >> 8u) / 16777216.0f;
}

ccl_device_inline float angelo_own(const uint seed, const int k)
{
  return angelo_unit(angelo_hash(int(seed), k, 4177));
}

ccl_device_inline float3 angelo_three(const uint h)
{
  return make_float3(float(h & 1023u), float((h >> 10u) & 1023u), float((h >> 20u) & 1023u)) /
         1023.0f;
}

ccl_device_inline float angelo_corner(const int3 c, const int3 o, const float3 f)
{
  const int3 q = make_int3(c.x + o.x, c.y + o.y, c.z + o.z);
  const float3 g = angelo_three(angelo_hash(q.x, q.y, q.z)) - make_float3(0.5f, 0.5f, 0.5f);
  const float3 d = f - make_float3(float(o.x), float(o.y), float(o.z));
  return 2.8f * dot(g, d);
}

ccl_device float angelo_noise(const float3 p)
{
  const float3 i = angelo_floor3(p);
  const float3 f = p - i;
  const float3 u = f * f * f * (f * (f * 6.0f - make_float3(15.0f, 15.0f, 15.0f)) +
                                make_float3(10.0f, 10.0f, 10.0f));
  const int3 c = make_int3(int(i.x), int(i.y), int(i.z));
  const float a = mix(
      mix(angelo_corner(c, make_int3(0, 0, 0), f), angelo_corner(c, make_int3(1, 0, 0), f), u.x),
      mix(angelo_corner(c, make_int3(0, 1, 0), f), angelo_corner(c, make_int3(1, 1, 0), f), u.x),
      u.y);
  const float b = mix(
      mix(angelo_corner(c, make_int3(0, 0, 1), f), angelo_corner(c, make_int3(1, 0, 1), f), u.x),
      mix(angelo_corner(c, make_int3(0, 1, 1), f), angelo_corner(c, make_int3(1, 1, 1), f), u.x),
      u.y);
  return mix(a, b, u.z);
}

ccl_device float angelo_fbm(const float3 p)
{
  return angelo_noise(p) +
         0.5f * angelo_noise(p * 2.03f + make_float3(17.3f, 5.1f, 9.7f)) +
         0.25f * angelo_noise(p * 4.11f + make_float3(3.7f, 41.3f, 23.9f));
}

ccl_device_inline float angelo_keep(const float w, const float px)
{
  return angelo_ss(1.0f, 3.0f, w / fmaxf(px, 1e-6f));
}

ccl_device float4 angelo_grains(const float3 p)
{
  const float3 i = angelo_floor3(p);
  const float3 f = p - i;
  const int3 c = make_int3(int(i.x), int(i.y), int(i.z));
  float a = 9.0f;
  float b = 9.0f;
  uint id = 0u;
  for (int k = 0; k < 27; k++) {
    const int ox = (k % 3) - 1;
    const int oy = ((k / 3) % 3) - 1;
    const int oz = (k / 9) - 1;
    const uint h = angelo_hash(c.x + ox, c.y + oy, c.z + oz);
    const float3 q = make_float3(float(ox), float(oy), float(oz)) + angelo_three(h) - f;
    const float d = dot(q, q);
    if (d < a) {
      b = a;
      a = d;
      id = h;
    }
    else if (d < b) {
      b = d;
    }
  }
  const float3 rnd = angelo_three((id * 0x9e3779b1u) ^ (id >> 13u));
  return make_float4(sqrtf(b) - sqrtf(a), rnd.x, rnd.y, rnd.z);
}

ccl_device_inline float3 angelo_to_yup(const float3 v)
{
  return make_float3(v.x, v.z, -v.y);
}

ccl_device_inline float3 angelo_to_zup(const float3 v)
{
  return make_float3(v.x, -v.z, v.y);
}

ccl_device_inline float angelo_svm_px(const ccl_private ShaderData *sd,
                                      const uint32_t path_flag,
                                      const float scale,
                                      const float min_fp)
{
  const float cos_v = fmaxf(fabsf(dot(sd->Ng, sd->wi)), 0.1f);
  float px = fmaxf(sd->dP * fabsf(scale) / cos_v, fmaxf(min_fp, 1e-6f));
  if (path_flag & PATH_RAY_DIFFUSE_ANCESTOR) {
    px = fmaxf(px, 0.05f * fabsf(scale) * sd->ray_length);
  }
  return px;
}

CCL_NAMESPACE_END
