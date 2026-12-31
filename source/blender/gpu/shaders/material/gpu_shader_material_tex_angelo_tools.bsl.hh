/* SPDX-FileCopyrightText: 2026 Andreas Xirtus (xirtus/Matsynth)
 * SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: MPL-2.0 */

/* Shared infinite-resolution procedural PBR primitives ported from Matsynth tools.wgsl
 * (commit 8b407c5, MPL-2.0) for Blender 5.3 EEVEE Next BSL. Zero texture bindings. */

#pragma once

#include "gpu_shader_codegen_lib.glsl"
#include "gpu_shader_material_interface.bsl.hh"

struct AngeloSolidRaw {
  float3 c;
  float r;
  float h;
};

float angelo_ss(float a, float b, float x)
{
  float t = clamp((x - a) / (b - a), 0.0f, 1.0f);
  return t * t * (3.0f - 2.0f * t);
}

uint angelo_hash(int x, int y, int z)
{
  uint h = uint(x) * 0x8da6b343u + uint(y) * 0xd8163841u + uint(z) * 0xcb1ab31fu;
  h ^= h >> 15u;
  h *= 0x2c1b3c6du;
  h ^= h >> 12u;
  h *= 0x297a2d39u;
  return h ^ (h >> 15u);
}

float angelo_unit(uint h)
{
  return float(h >> 8u) / 16777216.0f;
}

float angelo_own(uint seed, int k)
{
  return angelo_unit(angelo_hash(int(seed), k, 4177));
}

float3 angelo_three(uint h)
{
  return float3(float(h & 1023u), float((h >> 10u) & 1023u), float((h >> 20u) & 1023u)) / 1023.0f;
}

float angelo_corner(int3 c, int3 o, float3 f)
{
  int3 q = c + o;
  return 2.8f * dot(angelo_three(angelo_hash(q.x, q.y, q.z)) - float3(0.5f), f - float3(o));
}

float angelo_noise(float3 p)
{
  float3 i = floor(p);
  float3 f = p - i;
  float3 u = f * f * f * (f * (f * 6.0f - 15.0f) + 10.0f);
  int3 c = int3(i);
  float a = mix(
      mix(angelo_corner(c, int3(0, 0, 0), f), angelo_corner(c, int3(1, 0, 0), f), u.x),
      mix(angelo_corner(c, int3(0, 1, 0), f), angelo_corner(c, int3(1, 1, 0), f), u.x),
      u.y);
  float b = mix(
      mix(angelo_corner(c, int3(0, 0, 1), f), angelo_corner(c, int3(1, 0, 1), f), u.x),
      mix(angelo_corner(c, int3(0, 1, 1), f), angelo_corner(c, int3(1, 1, 1), f), u.x),
      u.y);
  return mix(a, b, u.z);
}

float angelo_fbm(float3 p)
{
  return angelo_noise(p) + 0.5f * angelo_noise(p * 2.03f + float3(17.3f, 5.1f, 9.7f)) +
         0.25f * angelo_noise(p * 4.11f + float3(3.7f, 41.3f, 23.9f));
}

float angelo_keep(float w, float px)
{
  return angelo_ss(1.0f, 3.0f, w / max(px, 1e-6f));
}

float4 angelo_grains(float3 p)
{
  float3 i = floor(p);
  float3 f = p - i;
  int3 c = int3(i);
  float a = 9.0f;
  float b = 9.0f;
  uint id = 0u;
  for (int k = 0; k < 27; k++) {
    int3 o = int3(k % 3, (k / 3) % 3, k / 9) - int3(1);
    uint h = angelo_hash(c.x + o.x, c.y + o.y, c.z + o.z);
    float3 q = float3(o) + angelo_three(h) - f;
    float d = dot(q, q);
    if (d < a) {
      b = a;
      a = d;
      id = h;
    }
    else if (d < b) {
      b = d;
    }
  }
  float3 rnd = angelo_three((id * 0x9e3779b1u) ^ (id >> 13u));
  return float4(sqrt(b) - sqrt(a), rnd.x, rnd.y, rnd.z);
}

/* Right-handed Z-up (Blender) <-> Y-up (Matsynth) orthogonal rotation (det = +1). */
float3 angelo_to_yup(float3 v)
{
  return float3(v.x, v.z, -v.y);
}

float3 angelo_to_zup(float3 v)
{
  return float3(v.x, -v.z, v.y);
}

float3 angelo_pow3(float3 v, float3 e)
{
  float3 s = max(v, float3(0.0f));
  return float3(pow(s.x, e.x), pow(s.y, e.y), pow(s.z, e.z));
}

float angelo_px_footprint(float3 sp, float min_fp, [[resource_table]] KernelGlobals &kg)
{
  float px = max(min_fp, 1e-6f);
#if defined(GPU_FRAGMENT_SHADER) || defined(GLSL_CPP_STUBS)
  float dscale = derivative_scale_get(kg);
  float3 dpx = gpu_dfdx(sp) * dscale;
  float3 dpy = gpu_dfdy(sp) * dscale;
  px = max(px, max(length(dpx), length(dpy)));
#endif
  return px;
}
