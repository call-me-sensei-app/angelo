// SPDX-License-Identifier: MIT OR Apache-2.0
// The small step on the device. Places are doubles and only used where a step starts and ends;
// everything the iterations touch is a move from there, in floats.
// Metal reads this text, too, see kernels.metal: there a pointer has to say whether it points at the thread's own (HERE) or into g
// (THERE), and what only one of the two has stands behind __METAL_VERSION__.
#ifndef __METAL_VERSION__
#include "layout.h"
__constant__ Device g;
#define F __device__ __forceinline__
#define OPERATOR F
#define HERE
#define THERE
#endif
typedef float3 f3; typedef double3 d3; typedef float4 f4;
// max(nan, 1) is 1, and nan > 0 is no: so a force that is no number can vanish and leave a wrong one that looks right. A build
// for the tests asks everything that goes into a max or min, and what is marked with ASK, and notes the line.
#ifdef ASKED
F bool odd(float v) { return (__float_as_uint(v) & 0x7fffffffu) > 0x7f800000u; }
F bool odd(double v) { return ((u64)__double_as_longlong(v) & u64(0x7fffffffffffffff)) > u64(0x7ff0000000000000); }
template <class T> F T ask(T v, int) { return v; }
// A call, or it takes minutes to build.
__device__ __noinline__ u64 within(u64 i, u64 n, const void *list) {
  if (i < n) return i;
  atomicAdd(g.asked.at + 3000 + ((const char *)list - (const char *)&g) / 8, 1);
  return 0;
}
F float ask(float v, int line) { if (odd(v)) atomicAdd(&g.asked[line], 1); return v; }
F double ask(double v, int line) { if (odd(v)) atomicAdd(&g.asked[line], 1); return v; }
#define ASK(v) ask(v, __LINE__)
#define max(a, b) max(ASK(a), ASK(b))
#define min(a, b) min(ASK(a), ASK(b))
#else
#define ASK(v) (v)
#endif
#ifndef __METAL_VERSION__ // it has those of f3, and metal.h those of d3
F f3 operator+(f3 a, f3 b) { return make_float3(a.x + b.x, a.y + b.y, a.z + b.z); }
F f3 operator-(f3 a, f3 b) { return make_float3(a.x - b.x, a.y - b.y, a.z - b.z); }
F f3 operator-(f3 a) { return make_float3(-a.x, -a.y, -a.z); }
F f3 operator*(f3 a, float s) { return make_float3(a.x * s, a.y * s, a.z * s); }
F void operator+=(f3 &a, f3 b) { a.x += b.x, a.y += b.y, a.z += b.z; }
F void operator-=(f3 &a, f3 b) { a.x -= b.x, a.y -= b.y, a.z -= b.z; }
F d3 operator+(d3 a, d3 b) { return make_double3(a.x + b.x, a.y + b.y, a.z + b.z); }
F d3 operator-(d3 a, d3 b) { return make_double3(a.x - b.x, a.y - b.y, a.z - b.z); }
F d3 operator*(d3 a, double s) { return make_double3(a.x * s, a.y * s, a.z * s); }
#endif
F float dot(f3 a, f3 b) { return a.x * b.x + a.y * b.y + a.z * b.z; }
F f3 cross(f3 a, f3 b) { return make_float3(a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x); }
F float norm(f3 a) { return sqrtf(dot(a, a)); }
F f3 unit(f3 a) { float l = ASK(norm(a)); return l > 0 ? a * (1 / l) : make_float3(0, 0, 0); }
F double dot(d3 a, d3 b) { return a.x * b.x + a.y * b.y + a.z * b.z; }
F d3 wide(f3 a) { return make_double3(a.x, a.y, a.z); }
F f3 thin(d3 a) { return make_float3(float(a.x), float(a.y), float(a.z)); }
F f3 xyz(f4 a) { return make_float3(a.x, a.y, a.z); }
F f4 four(f3 a, float w) { return make_float4(a.x, a.y, a.z, w); }
F f3 zero() { return make_float3(0, 0, 0); }
F int at(int4 a, int k) { return k == 0 ? a.x : k == 1 ? a.y : k == 2 ? a.z : a.w; }
F float at(f4 a, int k) { return k == 0 ? a.x : k == 1 ? a.y : k == 2 ? a.z : a.w; }
F int at(int3 a, int k) { return k == 0 ? a.x : k == 1 ? a.y : a.z; }
F float at(f3 a, int k) { return k == 0 ? a.x : k == 1 ? a.y : a.z; }
struct S3 { float xx, xy, xz, yy, yz, zz; }; // symmetric
F void add(HERE S3 &m, f3 a, float s) { m.xx += a.x * a.x * s, m.xy += a.x * a.y * s, m.xz += a.x * a.z * s, m.yy += a.y * a.y * s, m.yz += a.y * a.z * s, m.zz += a.z * a.z * s; }
F void add(HERE S3 &m, float s) { m.xx += s, m.yy += s, m.zz += s; }
F f3 mul(const HERE S3 &m, f3 a) { return make_float3(m.xx * a.x + m.xy * a.y + m.xz * a.z, m.xy * a.x + m.yy * a.y + m.yz * a.z, m.xz * a.x + m.yz * a.y + m.zz * a.z); }

// Sums that do not depend on the order: one part a block, added by whoever reads them.
#ifndef __METAL_VERSION__
template <int K> F void put(float *a, float *out, float *sh) {
  int lane = threadIdx.x & 31, warp = threadIdx.x >> 5;
  for (int k = 0; k < K; k++) {
    float s = a[k];
    for (int o = 16; o; o >>= 1)
      s += __shfl_down_sync(0xffffffff, s, o);
    if (lane == 0)
      sh[warp * K + k] = s;
  }
  __syncthreads();
  if (threadIdx.x < K) {
    float s = 0;
    for (int w = 0; w < 8; w++)
      s += sh[w * K + threadIdx.x];
    out[blockIdx.x * K + threadIdx.x] = s;
  }
}
// All K sums of a kernel before, for everybody.
template <int K> F void take(const float *in, int blocks, float *s) {
  for (int k = 0; k < K; k++) s[k] = 0;
  for (int b = threadIdx.x & 31; b < blocks; b += 32) {
    float q[K];
#pragma unroll
    for (int k = 0; k < K; k++) q[k] = in[b * K + k];
#pragma unroll
    for (int k = 0; k < K; k++) s[k] += q[k];
  }
#pragma unroll
  for (int k = 0; k < K; k++)
    for (int o = 16; o; o >>= 1) s[k] += __shfl_xor_sync(0xffffffff, s[k], o);
}
#endif
// Whole records in as few reads as there are.
F float low(int q) { return float(short(q)); }
F float high(int q) { return float(q >> 16); }
F float power(int e) { return __int_as_float((e + 127) << 23); }
F int closed(const HERE float *v, int n, HERE short *to) { // to 15 bits below the largest; its power of two
  float most = 0;
  for (int k = 0; k < n; k++) most = max(most, fabsf(v[k]));
  int e = most > 1e-30f ? ilogbf(most) + 1 - 15 : -126;
  float q = power(-e);
  for (int k = 0; k < n; k++) to[k] = short(max(-32767.f, min(32767.f, rintf(v[k] * q))));
  return e;
}
F Part load(const THERE Part *p) { int2 q = *(const THERE int2 *)p; return {q.x, __int_as_float(q.y)}; }
F f3 f3of(const HERE float *a) { return make_float3(a[0], a[1], a[2]); }
#define ITEM int i = blockIdx.x * 256 + threadIdx.x;
// Loads that wait for loads take longer than the arithmetic, so eight threads share an item with a long row.
#define TEAM 8
F float team(float s) {
  unsigned us = 0xffu << (threadIdx.x & 24);
#pragma unroll
  for (int o = 4; o; o >>= 1) s += __shfl_xor_sync(us, s, o);
  return s;
}
F f3 team(f3 a) { return make_float3(team(a.x), team(a.y), team(a.z)); }
F S3 team(S3 a) { return {team(a.xx), team(a.xy), team(a.xz), team(a.yy), team(a.yz), team(a.zz)}; }
F float lane(float s, int from) { return __shfl_sync(0xffu << (threadIdx.x & 24), s, from, TEAM); } // what another of the team has
F f3 lane(f3 a, int from) { return make_float3(lane(a.x, from), lane(a.y, from), lane(a.z, from)); }
#define CREWMAN int sub = threadIdx.x % TEAM, i = (blockIdx.x * 256 + threadIdx.x) / TEAM;
// Corners of cubes stand between cloth and body, from g.worn to g.c. In the iterations they have kernels of their own, and what
// goes over the others counts past them.
F int corners() { return g.c - g.worn; }
F int outer(int k) { return k < g.worn ? k : k + corners(); }
// First teams for the points, then single threads for what comes after them.
F int mixed(int k, HERE int &sub) {
  const int points = g.n - corners();
  if (k < points * TEAM) { sub = k % TEAM; return outer(k / TEAM); }
  sub = 0;
  return k - points * TEAM + g.n;
}
#ifdef __METAL_VERSION__ // for the kernels in kernels.metal
#define LAUNCHED
#define TAKEN(i, s) g.taken[i] = s
#define EXACT _Pragma("METAL fp math_mode(safe)")
#define NEEDY(i) if (listing) g.needy[atomicAdd(&g.count[3], 1)] = i
#else
#define TAKEN(i, s)
#define EXACT // no liberties with the order of sums here
#define NEEDY(i)
#define LAUNCHED extern "C" __global__
#endif
#define TEAMED(name, params, args) LAUNCHED void name params { CREWMAN name##_ args; }
// Every stage is a function of an item; launched it gets a thread for each.
#define KERNEL(name, params, args) LAUNCHED void name params { ITEM name##_ args; }

// ---- laws
F float barrier1(float u) { return -2 * (u - 1) * logf(u) - (u - 1) * (u - 1) / u; }
F float barrier2(float u) { float a = (u - 1) / u; return -2 * logf(u) - 4 * a + a * a; }
F float brake1(float u, float from) { return u < from ? (3 * u - 2 - 1 / u) * (from - u) : 0; }
F float brake2(float u, float from) { return u < from ? 1 / u + 2 - 3 * u + (1 / (u * u) + 3) * (from - u) : 0; }
// How hard a touch presses as the step starts. Pressed below its core there is no barrier, so it goes on straight from `low` as in `law`:
// the logarithm there is none, and one such touch took the friction from all that share a point with it.
F float presses(float u, float force, float low) {
  if (!(ASK(u) < 1)) return 0;
  float e = max(u, low);
  return ASK(-force * (barrier1(e) + barrier2(e) * (u - e)));
}
struct Touch { f3 n, m, slip; float u0, rub, layer, force, low, soft, start; };
F Touch touch(int i) {
  f4 n = g.tn[i], m = g.tm[i], l = g.tl[i], s = g.ts[i];
  return {xyz(n), xyz(m), xyz(s), n.w, m.w, l.x, l.y, l.z, l.w, s.w};
}
F void law(const HERE Touch &t, float s, HERE float &f, HERE float &k, bool tangent) {
  f = k = 0;
  float u = ASK(t.u0 + s / t.layer);
  if (u < 1) {
    float e = max(u, t.low);
    f = t.force * (barrier1(e) + t.soft * brake1(e, t.start));
    if (tangent || u < e)
      k = t.force * (barrier2(e) + t.soft * brake2(e, t.start)) / t.layer;
    if (u < e)
      f += k * (u - e) * t.layer;
    ASK(f), ASK(k);
  }
}
// A seam, a strut or a point on a spring lies among the touches as one without a layer. Its slip is the way from one end to the other,
// its start what damping adds to its stiffness. That of a point on a spring is in n.x, and what it pulls with at rest in n.y, n.z and start.
F f3 pulled(const HERE Touch &t, f3 z, HERE float &across, HERE float &along, HERE f3 &u) {
  const float length = t.force;
  u = t.slip + z, along = 0;
  float l = ASK(norm(u)), y = l - length;
  if (length < 0) { across = t.n.x; return u * across + make_float3(t.n.y, t.n.z, t.start); }
  if (!(length > 0)) { across = t.n.x; return u * across; }
  across = 0;
  if (!(l > 0)) return zero();
  float k = y > 0 ? t.n.x : t.n.y, f = k * y;
  if (f > t.n.z) f = t.n.z, k = f / y;
  if (t.start > 0) f += t.start * dot(z, u + t.slip) / (l + norm(t.slip)), k += t.start;
  across = max(0.f, f / l), along = (k - across) / (l * l); // pushed together it would rather turn away, which is left out
  return u * (f / l);
}
F f3 tug(const HERE Touch &t, f3 z, HERE float &kn, HERE float &across, HERE float &along, HERE f3 &u, bool tangent) {
  if (t.layer < 0) { kn = 0; return pulled(t, z, across, along, u); }
  float f;
  law(t, dot(t.n, z), f, kn, tangent);
  f3 r = t.n * f;
  across = along = 0, u = zero();
  if (t.rub > 0) {
    u = z + t.slip, u -= t.m * dot(u, t.m);
    float l = ASK(norm(u));
    across = ASK(t.rub) * (l >= g.now->eps ? 1 / l : (2 - l / g.now->eps) / g.now->eps);
    r += u * across;
    if (tangent && l > 0)
      along = (t.rub * (l >= g.now->eps ? 0 : (2 - 2 * l / g.now->eps) / g.now->eps) - across) / (l * l);
  }
  return r;
}
// Skin on the way to its place. In view it is quick, or one could see it.
F bool firm(int i) { return g.kind[i] != 1; } // 0: in view, 1: inside another part, 2: on the crease between
F float paceOf(int i) { return i < g.c ? max(g.quick, g.brisk) : firm(i) ? g.quick : g.pace; } // held cloth: as fast as the scene goes
F bool slack(int i) { return g.slack && g.soft[i] > 0; } // held cloth that gives way, by the same law
F f3 flesh(int i, f3 d, HERE float &k, HERE float &along, HERE f3 &u) {
  float y = g.soft[i];
  u = d + g.slipG[i];
  float l = 1 / sqrtf(dot(u, u) + g.start * g.start), f = y * (l + 1 / g.depth), q = y / (paceOf(i) * g.now->h);
  k = ASK(f + q), along = -y * l * l * l;
  return u * f + (d - g.hereG[i]) * q;
}
F void strand(f3 law, float e, HERE float &f, HERE float &k) { // stiffness at 0, bow, end
  if (law.y == 0) { f = law.x * e, k = law.x; return; }
  float q = min(e, law.z), t = law.y * q / law.z;
  k = law.x / ((1 - t) * (1 - t)), f = law.x * q / (1 - t) + k * (e - q);
}
F void tense(const HERE Law &l, int a, float e, HERE float &f, HERE float &k) {
  float own = a ? l.own[1] : l.own[0];
  if (e < 0) {
    float b = a ? l.buckle[1] : l.buckle[0], all = a ? l.all[1] : l.all[0];
    if (!(all > 0) || !(b > 0))
      f = all * e, k = all;
    else {
      float t = expm1f(all * e / b);
      f = b * t, k = all * (1 + t);
    }
  } else
    strand(a ? make_float3(l.weft[0], l.weft[1], l.weft[2]) : make_float3(l.warp[0], l.warp[1], l.warp[2]), e, f, k);
  f -= own * e, k -= own, ASK(f), ASK(k);
}
F Law lawOf(int i) { const THERE int4 *q = (const THERE int4 *)(g.law + g.wove[i]); Law l; HERE int4 *to = (HERE int4 *)&l; to[0] = q[0], to[1] = q[1], to[2] = q[2]; return l; }

// ---- a step begins
F f3 within(f3 a, float most) { float l = norm(a); return l > most ? a * (most / l) : a; }
F float airOf(int i) { return 1 + g.kin[i].x * g.now->h; } // what drag adds to inertia
F void begin_(int i, float from, float part, int first) {
  if (i >= g.n) return;
  d3 x = g.x[i], goal = g.old[i] + (g.end[i] - g.old[i]) * double(part), was = g.old[i] + (g.end[i] - g.old[i]) * double(from);
  g.x0[i] = x, g.was[i] = was, g.goal[i] = goal, g.origin[i] = x + g.slide[i] * double(g.now->size);
  f3 move;
  if (i >= g.c) {
    f3 off = thin(x - goal), step = thin(goal - was);
    g.slipG[i] = off, g.hereG[i] = step;
    // Skin gives way only where cloth is caught. All other stays on its path, and what gave way is held again once it is back.
    float full = (g.kind[i] == 1 ? g.flesh : g.kind[i] == 2 ? g.crease : g.firmness) * g.point[i];
    if (g.tight[i] > 3e5f) full = g.tight[i] * g.point[i];
    if (g.tight[i]) g.soft[i] = full;
    else if (g.soft[i] > 0) g.soft[i] = norm(off + step) < g.start ? 0 : max(g.soft[i], g.firmness * g.point[i]);
    g.held[i] = !(g.soft[i] > 0);
    if (g.held[i]) { // for the whole step, the iterations don't touch it
      g.toward[i] = g.res[i] = g.alone[i] = make_float4(0, 0, 0, 0);
      if (g.hangs) g.ago[i] = g.res[i];
    }
  }
  if (g.held[i]) { // on its path. What it is late by it makes up as fast as it goes
    f3 late = thin(x - was);
    move = thin(goal - was);
    float l = norm(late), most = norm(move) + paceOf(i) * g.now->h;
    if (i < g.c && l <= most) move = thin(goal - x);
    else move -= l > most ? late * (most / l) : late;
  }
  else if (i < g.c) {
    if (slack(i)) g.slipG[i] = thin(x - goal), g.hereG[i] = thin(goal - was);
    f3 v = g.v[i];
    move = v * g.now->h;
    // What the last pass left undone is done now: lost for good it would slow the cloth down, step after step. But no more
    // than free cloth may be late by. What contacts squeeze keeps more, and would be thrown when they open.
    f3 late = zero();
    if (i >= g.worn) late = from > 0 ? g.owed[i - g.worn] * (g.now->h / airOf(i)) : zero(); // corners of solids: see finish_
    else if (!first) {
      float each = g.now->before * g.now->h / airOf(i);
      f3 all = xyz(g.smooth[g.plot[i]]);
      late = within((all + xyz(g.spill[g.plot[i]])) * each, g.carry);
      if (g.mass[i] > 0) late += within(xyz(g.res[i]) * (1 / g.mass[i]) - all, g.carry / (g.now->before * g.now->before)) * each;
    }
    f3 fall = make_float3(g.grav[0], g.grav[1], g.grav[2]);
    if (g.fields) fall += g.field[i];
    g.yr[i] = (v + fall * g.now->h) * (g.now->h / airOf(i)) + late;
    // What a plot is late by it makes up together, as far as contacts can't hold it: squeezed it would only run into them. Evenly from plot to plot, a jump between two would be a strain.
    if (!first) {
      f3 all = zero();
      int near = g.rs[i + 1] - g.rs[i];
      for (int e = 0; e < near; e++) { f4 q = g.smooth[g.plot[g.rc[g.rs[i] + e]]]; all += xyz(q) * q.w; }
      move += all * (g.now->before * g.now->h / (airOf(i) * near));
    }
  } else
    move = thin(goal - was);
  g.d0[i] = four(move, norm(move)), g.d[i] = g.d0[i], g.tame[i] = 1, g.lim[i] = __float_as_uint(1.f);
}
KERNEL(begin, (float from, float part, int first), (i, from, part, first))
// A push on the triangles, and the air they move through, before anything moves.
F void blow_(int i, int) {
  if (i >= g.c) return;
  f3 s = zero(), gust = make_float3(g.gust[0], g.gust[1], g.gust[2]);
  S3 b = {0, 0, 0, 0, 0, 0};
  for (int k = g.cs[i]; k < g.cs[i + 1]; k++) {
    int4 t = g.sheet[g.cc[k] >> 7];
    f3 a = cross(thin(g.x[t.y] - g.x[t.x]), thin(g.x[t.z] - g.x[t.x]));
    float l = norm(a);
    if (!(l > 0)) continue;
    s += a * (dot(a, g.thrust[g.c + t.w]) / (6 * l));
    if (g.rho > 0) {
      f3 n = a * (1 / l), u = gust - (g.v[t.x] + g.v[t.y] + g.v[t.z]) * (1 / 3.f);
      float q = g.rho * l / 12 / g.now->h, across = 1.17f * fabsf(dot(u, n)), along = .02f * norm(u);
      add(b, q * along), add(b, n, q * (across - along));
    }
  }
  if (g.lured) {
    f4 q = g.lure[i]; d3 o = g.x[i];
    add(b, q.w), s += (xyz(q) - gust * g.now->h - make_float3(float(o.x - g.centre[0]), float(o.y - g.centre[1]), float(o.z - g.centre[2]))) * q.w;
  }
  g.thrust[i] = s, g.breeze0[i] = make_float3(b.xx, b.xy, b.xz), g.breeze1[i] = make_float3(b.yy, b.yz, b.zz);
}
KERNEL(blow, (int), (i, 0))

// ---- pairs
F f3 lower(d3 a, d3 b, float r) { return make_float3(float(min(a.x, b.x)) - r, float(min(a.y, b.y)) - r, float(min(a.z, b.z)) - r); }
F f3 upper(d3 a, d3 b, float r) { return make_float3(float(max(a.x, b.x)) + r, float(max(a.y, b.y)) + r, float(max(a.z, b.z)) + r); }
// Rooms go along with the cloth: what all have in common brings nobody closer to anybody. g.drift: how far that is since the
// search, and in this step.
F void boxes_(int i, float steps, float margin) {
  if (i >= g.n) return;
  f3 way = xyz(g.d[i]) - g.drift[1];
  d3 a = g.x0[i], b = a + wide(way) * double(steps);
  float own = g.half[i], r = .05f * norm(way) * steps + margin + (g.held[i] ? 0 : own + (i < g.c ? 0 : (firm(i) ? 1.5f * g.quick : 3 * g.pace) * g.now->h * steps)) + 2e-7f; // skin on its way back
  g.roomLo[i] = four(lower(a, b, r), 0), g.roomHi[i] = four(upper(a, b, r), 0);
  r += own;
  g.boxLo[i] = four(lower(a, b, r), 0), g.boxHi[i] = four(upper(a, b, r), 0);
}
KERNEL(boxes, (float steps, float margin), (i, steps, margin))
F bool inner(int i) { return g.cells && i < g.c && g.cellFrom[i] < g.cellFrom[i + 1]; } // nothing touches the inside of a solid
F void roomy_(int i, int) { // is where it is going still in the room that was searched?
  if (i >= g.n || inner(i)) return;
  f3 way = xyz(g.d[i]) - g.drift[1];
  d3 a = g.x0[i] - wide(g.drift[0]), e = a + wide(way);
  float r = g.held[i] ? 0 : .05f * norm(way);
  f4 lo = g.roomLo[i], hi = g.roomHi[i];
  if (min(a.x, e.x) - r < lo.x || min(a.y, e.y) - r < lo.y || min(a.z, e.z) - r < lo.z || max(a.x, e.x) + r > hi.x || max(a.y, e.y) + r > hi.y || max(a.z, e.z) + r > hi.z) atomicAdd(&g.count[4], 1);
}
KERNEL(roomy, (int), (i, 0))
F void refit_(int i, int) {
  if (i >= g.leaves) return;
  int k = g.leaf[i], item = g.node[k].y;
  f4 lo, hi;
  if (g.node[k].w) {
    int2 e = g.edge[item];
    f4 a = g.boxLo[e.x], b = g.boxLo[e.y], c = g.boxHi[e.x], d = g.boxHi[e.y];
    lo = make_float4(min(a.x, b.x), min(a.y, b.y), min(a.z, b.z), 0), hi = make_float4(max(c.x, d.x), max(c.y, d.y), max(c.z, d.z), 0);
  } else {
    int3 t = g.face[item];
    f4 a = g.boxLo[t.x], b = g.boxLo[t.y], e = g.boxLo[t.z], c = g.boxHi[t.x], d = g.boxHi[t.y], f = g.boxHi[t.z];
    lo = make_float4(min(min(a.x, b.x), e.x), min(min(a.y, b.y), e.y), min(min(a.z, b.z), e.z), 0);
    hi = make_float4(max(max(c.x, d.x), f.x), max(max(c.y, d.y), f.y), max(max(c.z, d.z), f.z), 0);
  }
  g.lo[k] = lo, g.hi[k] = hi;
#ifndef __METAL_VERSION__ // there raise_ does it, level by level
  for (k = g.up[k]; k >= 0; k = g.up[k]) {
    __threadfence();
    if (atomicAdd(&g.met[k], 1) == 0) return;
    __threadfence();
    f4 a = g.lo[k + 1], b = g.lo[g.node[k].z], c = g.hi[k + 1], d = g.hi[g.node[k].z];
    g.lo[k] = make_float4(min(a.x, b.x), min(a.y, b.y), min(a.z, b.z), 0), g.hi[k] = make_float4(max(c.x, d.x), max(c.y, d.y), max(c.z, d.z), 0);
  }
#endif
}
KERNEL(refit, (int), (i, 0))
F void clean_(int i, int what) { // counters of the trees, or the count itself
  if (what == 0 && i < g.nodes) g.met[i] = 0;
  if (what == 1 && i < g.n + 1) g.cnt[i] = 0;
  if (what == 2 && i < g.n) g.allow[i] = 0x3f800000u, g.allowNew[i] = 0x3f800000u;
}
KERNEL(clean, (int what), (i, what))

F void pointTriangle(f3 p, f3 a, f3 b, f3 c, HERE float *w) {
  f3 ab = b - a, ac = c - a, ap = p - a;
  float l1 = dot(ab, ab), l2 = dot(ac, ac), l3 = dot(ab, ac);
  f3 nn = cross(ab, ac);
  if (dot(nn, nn) <= 1e-10f * l1 * l2) { // no area worth the name: the nearest place on its sides
    f3 q[3] = {a, b, c};
    float best = 1e30f;
    for (int k = 0; k < 3; k++) {
      f3 e = q[(k + 1) % 3] - q[k];
      float l = dot(e, e), v = l > 0 ? min(1.f, max(0.f, dot(p - q[k], e) / l)) : 0, f = norm(q[k] + e * v - p);
      if (f < best) best = f, w[k] = 1 - v, w[(k + 1) % 3] = v, w[(k + 2) % 3] = 0;
    }
    return;
  }
  float d1 = dot(ab, ap), d2 = dot(ac, ap);
  if (d1 <= 0 && d2 <= 0) { w[0] = 1, w[1] = w[2] = 0; return; }
  f3 bp = p - b;
  float d3 = dot(ab, bp), d4 = dot(ac, bp);
  if (d3 >= 0 && d4 <= d3) { w[1] = 1, w[0] = w[2] = 0; return; }
  float vc = d1 * d4 - d3 * d2;
  if (vc <= 0 && d1 >= 0 && d3 <= 0) { float v = d1 / (d1 - d3); w[0] = 1 - v, w[1] = v, w[2] = 0; return; }
  f3 cp = p - c;
  float d5 = dot(ab, cp), d6 = dot(ac, cp);
  if (d6 >= 0 && d5 <= d6) { w[2] = 1, w[0] = w[1] = 0; return; }
  float vb = d5 * d2 - d1 * d6;
  if (vb <= 0 && d2 >= 0 && d6 <= 0) { float v = d2 / (d2 - d6); w[0] = 1 - v, w[1] = 0, w[2] = v; return; }
  float va = d3 * d6 - d5 * d4;
  if (va <= 0 && d4 - d3 >= 0 && d5 - d6 >= 0) { float v = (d4 - d3) / ((d4 - d3) + (d5 - d6)); w[0] = 0, w[1] = 1 - v, w[2] = v; return; }
  float s = 1 / (va + vb + vc);
  w[1] = vb * s, w[2] = vc * s, w[0] = 1 - w[1] - w[2];
}
// a b - c d and the cross product, right to the last digits even where both products are nearly the same (Kahan).
F float less(float a, float b, float c, float d) { EXACT float w = c * d; return fmaf(a, b, -w) + fmaf(-c, d, w); }
F f3 square(f3 a, f3 b) { return make_float3(less(a.y, b.z, a.z, b.y), less(a.z, b.x, a.x, b.z), less(a.x, b.y, a.y, b.x)); }
F void edgeEdge(f3 p, f3 q, f3 r, f3 s, HERE float *w) {
  f3 d1 = q - p, d2 = s - r, o = p - r, n = square(d1, d2);
  float a = dot(d1, d1), e = dot(d2, d2), f = dot(d2, o), c = dot(d1, o), b = dot(d1, d2), den = dot(n, n);
  float u = den > 1e-12f * a * e ? min(1.f, max(0.f, dot(square(d2, o), n) / den)) : 0, v = e > 0 ? (b * u + f) / e : -1;
  if (v < 0) v = 0, u = a > 0 ? min(1.f, max(0.f, -c / a)) : 0;
  else if (v > 1) v = 1, u = a > 0 ? min(1.f, max(0.f, (b - c) / a)) : 0;
  w[0] = 1 - u, w[1] = u, w[2] = 1 - v, w[3] = v;
}
// How far the two sides of a pair lie apart in direction n.
F float parted(const HERE f3 *q, bool edges, f3 n) {
  float a = dot(n, q[0]), b = max(dot(n, q[2]), dot(n, q[3]));
  return edges ? min(a, dot(n, q[1])) - b : a - max(b, dot(n, q[1]));
}
// Direction and distance; signed weights. The difference of the closest places is short against the
// sides, so its direction is rounded badly. It is square to the sides that it lies on, which are not.
F f4 nearest(const HERE f3 *q, bool edges, HERE float *w) {
  f3 side[2], o;
  int m = 0;
  if (edges) {
    edgeEdge(q[0], q[1], q[2], q[3], w);
    if (w[0] > 0 && w[1] > 0) side[m++] = q[1] - q[0];
    if (w[2] > 0 && w[3] > 0) side[m++] = q[3] - q[2];
    w[2] = -w[2], w[3] = -w[3];
  } else {
    w[0] = 1, pointTriangle(q[0], q[1], q[2], q[3], w + 1);
    int on = w[1] > 0 ? 1 : w[2] > 0 ? 2 : 3;
    for (int k = on + 1; k < 4; k++) if (w[k] > 0) side[m++] = q[k] - q[on];
    for (int k = 1; k < 4; k++) w[k] = -w[k];
  }
  o = q[0] * w[0] + q[1] * w[1] + q[2] * w[2] + q[3] * w[3];
  if (m == 2) {
    f3 n = square(side[0], side[1]);
    float l = dot(n, n);
    if (l > 1e-12f * dot(side[0], side[0]) * dot(side[1], side[1])) {
      n = n * (1 / sqrtf(l));
      float d = dot(n, o);
      return d < 0 ? four(-n, -d) : four(n, d);
    }
  }
  if (m) o -= side[0] * (dot(o, side[0]) / dot(side[0], side[0]));
  float d = norm(o);
  if (!(d > 0)) return make_float4(0, 0, 0, 0);
  o = o * (1 / d);
  // On a long side rounding tells an end from a place just beside it no more, and what then points from one to the other does not
  // part them: a cloth point above the diagonal of a floor. The widest gap of all directions is the distance, so the common normal is asked too.
  float gap = parted(q, edges, o);
  if (gap < .99f * d) {
    f3 n = edges ? square(q[1] - q[0], q[3] - q[2]) : square(q[2] - q[1], q[3] - q[1]);
    float l = norm(n);
    if (l > 0) {
      n = n * ((dot(n, o) < 0 ? -1 : 1) / l);
      float other = parted(q, edges, n);
      if (other > gap && other > 0) return four(n, other);
    }
  }
  return four(o, d);
}
F u64 name(int4 v, bool edges) {
  u64 k = edges ? u64(0x9e3779b97f4a7c15) : u64(0x2545f4914f6cdd1d);
  for (int j = 0; j < 4; j++) k = (k ^ (u64)(at(v, j) + 1)) * u64(0xff51afd7ed558ccd), k ^= k >> 32;
  return k ? k : 1;
}
F unsigned lower(u64 name) { unsigned k = unsigned(name); return k ? k : 1; } // 0 is a free place
F bool meets(f4 lo, f4 hi, f4 a, f4 b) { return lo.x <= b.x && a.x <= hi.x && lo.y <= b.y && a.y <= hi.y && lo.z <= b.z && a.z <= hi.z; }
// What goes through a point or an edge or triangle of the cloth, see Scene::ghost: 1 its own fabric, 2 bodies, 4 other fabrics.
F int openPoint(int i) { return g.ghosts && i < g.c ? __float_as_int(g.kin[i].w) : 0; }
F int openPart(int k) { return g.ghosts ? g.open[k] : 0; } // triangles, then edges
F bool lifted(int i) { return g.lured && i < g.c && g.astray[i] & 2; } // it comes out of a body and doesn't feel any
// Whether two things go through each other: what goes through either, and a point of each. Only asked if g.ghosts or g.strict.
F bool passing(int bits, int i, int j, bool body) {
  if (body) return bits & 2;
  int bit = 1;
  if (g.kinds) {
    int a = __float_as_int(g.kin[i].z), b = __float_as_int(g.kin[j].z);
    if (g.rubs[a * g.kinds + b] < 0) return true;
    if (a != b) bit = 4;
  }
  return bits & bit;
}
// How close two points come, the second a body's if one is.
F float reaches(int i, int j, bool body) { return body && g.apart ? g.away[i].x + g.away[i].y * g.half[j] : g.half[i] + g.half[j]; }
// False: far more than there is room for, and who hears that looks no further. So the count ends at four times the room and one for each
// who looks, whatever there is to find: it can't run over, and a crowd takes no longer than a few full lists. Up to there it is right.
F bool found(int4 v, bool edges, bool body, float reach, float area, float blunt) {
  if (g.lured) {
    int q[4] = {g.astray[v.x], g.astray[v.y], g.astray[v.z], g.astray[v.w]}, m = edges ? 2 : 1;
    if (q[0] & q[1] & q[2] & q[3] & (body ? 1 << 30 : 1)) return true;
    for (int i = 0; i < m; i++) for (int j = m; j < 4; j++) {
      int a = q[i] >> 16 & 0x3fff, b = q[j] >> 16 & 0x3fff;
      if (a && a == (q[j] >> 2 & 0x3fff) || b && b == (q[i] >> 2 & 0x3fff)) return true;
    }
  }
  if (g.lured && body) for (int j = 0; j < 4; j++) if (lifted(at(v, j))) return true;
  if (!body) { // neighbours in the sheet that are closer at rest than its thickness
    f3 q[4]; float w[4];
    for (int j = 0; j < 4; j++) q[j] = g.still[at(v, j)] - g.still[v.x];
    f4 r = nearest(q, edges, w);
    if (r.w < reach && g.woven && g.woven[v.x] && g.woven[v.x] == g.woven[v.y] && g.woven[v.x] == g.woven[v.z] && g.woven[v.x] == g.woven[v.w]) return true;
    if (.8f * r.w < reach * 1.0001f && g.hashSize) {
      u64 k = name(v, edges);
      for (unsigned s = unsigned(k) % g.hashSize;; s = (s + 1) % g.hashSize) {
        if (!g.hkey[s]) break;
        if (g.hkey[s] == k) { reach = g.hreach[s]; break; }
      }
      if (!(reach > 0)) return true;
    }
    if (g.ajar > 0 && r.w <= .001f * reach) { // two sides of a cut: no wider than they have come apart
      int m = edges ? 2 : 1; bool one = false;
      for (int i = 0; i < m; i++) for (int j = m; j < 4; j++) one |= g.twin[at(v, i)] == g.twin[at(v, j)];
      if (one) {
        for (int j = 0; j < 4; j++) q[j] = thin(g.x[at(v, j)] - g.x[v.x]);
        reach *= max(g.ajar, min(1.f, .8f * nearest(q, edges, w).w / reach));
      }
    }
  }
  int k = atomicAdd(&g.count[0], 1);
  if (k >= g.maxPairs) return k / 4 < g.maxPairs;
  g.pv[k] = v, g.pr[k] = make_float4(reach, area, blunt, edges * 2 + body);
  return true;
}
// Items: points against cloth faces, cloth points against body faces, cloth edges against cloth's, against the body's.
F void search_(int i, int) {
  int kind = 0, all[4] = {g.n, g.c, g.clothEdges, g.clothEdges};
  while (kind < 4 && i >= all[kind]) i -= all[kind++];
  if (kind == 4 || g.treeEnd[kind] == g.treeAt[kind]) return;
  if (!kind && i >= g.c && g.kind[i] == 3) return; // on no face any more
  int side = kind & 1;
  f4 lo, hi;
  int2 e = make_int2(i, i);
  if (kind < 2) lo = g.boxLo[i], hi = g.boxHi[i];
  else {
    e = g.edge[i];
    f4 a = g.boxLo[e.x], b = g.boxLo[e.y], c = g.boxHi[e.x], d = g.boxHi[e.y];
    lo = make_float4(min(a.x, b.x), min(a.y, b.y), min(a.z, b.z), 0), hi = make_float4(max(c.x, d.x), max(c.y, d.y), max(c.z, d.z), 0);
  }
  if (g.apart && (side || kind == 0 && i >= g.c)) { // from bodies cloth may stay further away than from cloth
    float more = i >= g.c && !kind ? g.widest : max(g.away[e.x].x, g.away[e.y].x);
    lo = make_float4(lo.x - more, lo.y - more, lo.z - more, 0), hi = make_float4(hi.x + more, hi.y + more, hi.z + more, 0);
  }
  bool still = g.held[e.x] && g.held[e.y];
  for (int k = g.treeAt[kind]; k < g.treeEnd[kind];) {
    int4 q = g.node[k];
    if (!meets(lo, hi, g.lo[k], g.hi[k])) { k = q.x; continue; }
    k++;
    if (q.y < 0) continue;
    if (kind < 2) {
      int3 t = g.face[q.y];
      if (t.x == i || t.y == i || t.z == i || still && g.held[t.x] && g.held[t.y] && g.held[t.z]) continue;
      float area = side ? g.point[i] : i >= g.c ? (g.point[t.x] + g.point[t.y] + g.point[t.z]) / 3 : g.point[i] / 2;
      bool body = side || i >= g.c;
      if ((g.ghosts || g.strict) && passing(openPoint(i) | (side ? 0 : openPart(q.y)), i, t.x, body)) continue;
      if (!found(make_int4(i, t.x, t.y, t.z), false, body, i < g.c ? reaches(i, t.x, side) : reaches(t.x, i, true), area, 0)) return;
    } else {
      int2 b = g.edge[q.y];
      if (!side && q.y <= i || e.x == b.x || e.x == b.y || e.y == b.x || e.y == b.y || still && g.held[b.x] && g.held[b.y]) continue;
      if ((g.ghosts || g.strict) && passing(openPart(g.clothFaces + i) | (side ? 0 : openPart(g.clothFaces + q.y)), e.x, b.x, side)) continue;
      f3 u = g.still[e.y] - g.still[e.x], w = g.still[b.y] - g.still[b.x];
      if (!found(make_int4(e.x, e.y, b.x, b.y), true, side, reaches(e.x, b.x, side), side ? g.edgeArea[i] : (g.edgeArea[i] + g.edgeArea[q.y]) / 4,
                 .01f * dot(u, u) * dot(w, w))) return;
    }
  }
}
KERNEL(search, (int), (i, 0))

// ---- which skin may give way. Body triangles that leave some place on the cloth nowhere to go until the next look:
// no small shift keeps it a thickness clear of all that is about to be around it. Small is what it can slip out of a
// closing wedge; in one narrower than the angle of friction it is stuck.
F d3 path(int i, float part) { return g.old[i] + (g.end[i] - g.old[i]) * double(part); }
F void spans_(int i, float part, float ahead) {
  if (i >= g.n) return;
  // Where the skin that is here goes. The point itself may be put elsewhere on it.
  d3 a = g.x[i], b = i < g.c ? a : path(i, part + ahead) - g.slide[i] * double(ahead), o = make_double3(g.centre[0], g.centre[1], g.centre[2]);
  float r = i < g.c ? 2 * g.skin : 0;
  g.boxLo[i] = four(lower(a, b, r), 0), g.boxHi[i] = four(upper(a, b, r), 0);
  g.spot[i] = four(thin(a - o), norm(thin(b - a)));                                                                      // to its place
  g.aim[i] = four(thin(b - o), i < g.c ? 0 : norm(thin((g.end[i] - g.old[i]) * double(ahead) - g.slide[i] * double(ahead)))); // along its way
  g.tight[i] = 0;
}
KERNEL(spans, (float part, float ahead), (i, part, ahead))
// A place on the cloth. Solids may be pressed closer than their skin is thick: no closer than now will do. They also press harder.
F float bears(int i) { return g.bears ? g.bears[i] : 0; } // Pa that skin holds against this solid, 0: no solid
F void judge(f3 p, float solid) {
  const int sides = 64;
  f4 side[sides]; int who[sides], s = 0;
  float far = 0, r = 2 * g.skin; bool ok = true;
  f4 lo = make_float4(p.x + g.centre[0] - r, p.y + g.centre[1] - r, p.z + g.centre[2] - r, 0), hi = make_float4(lo.x + 2 * r, lo.y + 2 * r, lo.z + 2 * r, 0);
  for (int k = g.treeAt[1]; k < g.treeEnd[1];) {
    int4 q = g.node[k];
    if (!meets(lo, hi, g.lo[k], g.hi[k])) { k = q.x; continue; }
    k++;
    if (q.y < 0) continue;
    int3 u = g.face[q.y];
    f4 A = g.spot[u.x], B = g.spot[u.y], C = g.spot[u.z];
    f3 z[4] = {p, xyz(A), xyz(B), xyz(C)}; float w[4];
    f4 n = nearest(z, false, w);
    if (!(n.w < r + max(A.w, max(B.w, C.w))) || !(n.w > 0)) continue;
    A = g.aim[u.x], B = g.aim[u.y], C = g.aim[u.z];
    float gap = dot(xyz(n), p - xyz(A) * fabsf(w[1]) - xyz(B) * fabsf(w[2]) - xyz(C) * fabsf(w[3])) - (solid > 0 ? min(g.skin, n.w) : g.skin);
    if (s < sides) side[s] = four(xyz(n), gap), who[s++] = q.y; else atomicAdd(&g.count[8], 1);
    ok &= gap >= -.1f * g.skin, far = max(far, max(A.w, max(B.w, C.w)));
  }
  if (ok) return;
  far = g.skin + far * g.slipping;
  f3 move = zero();
  for (int j = 0; j < 50; j++) {
    bool any = false;
    for (int k = 0; k < s; k++) if (float y = side[k].w + dot(xyz(side[k]), move); y < 0) move -= xyz(side[k]) * y, any = true;
    if (!any) break;
    if (float l = norm(move); l > far) move = move * (far / l);
  }
  // Whoever was served last looks fine, so go round once more and note who still has to push.
  for (int turn = 0; turn < 2; turn++)
    for (int k = 0; k < s; k++)
      if (float y = side[k].w + dot(xyz(side[k]), move); y < -.1f * g.skin) {
        move -= xyz(side[k]) * y;
        int3 u = g.face[who[k]];
        for (int j = 0; j < 3; j++) atomicMax(&g.tight[at(u, j)], max(1, int(solid)));
      }
}
// Points, middles of edges and of triangles, and wherever a corner of the body points at the cloth.
F void caught_(int i, int) {
  if (i < g.c) { if (!(openPoint(i) & 2) && !lifted(i)) judge(xyz(g.spot[i]), bears(i)); }
  else if (i < g.n) {
    if (g.kind[i] == 3) return; // on no face any more
    f4 y = g.spot[i], lo = g.boxLo[i], hi = g.boxHi[i];
    for (int k = g.treeAt[0]; k < g.treeEnd[0];) {
      int4 q = g.node[k];
      if (!meets(lo, hi, g.lo[k], g.hi[k])) { k = q.x; continue; }
      k++;
      if (q.y < 0) continue;
      int3 t = g.face[q.y];
      if (openPart(q.y) & 2 || lifted(t.x) || lifted(t.y) || lifted(t.z)) continue;
      f3 z[4] = {xyz(y), xyz(g.spot[t.x]), xyz(g.spot[t.y]), xyz(g.spot[t.z])}; float w[4];
      f4 n = nearest(z, false, w);
      if (n.w < 2 * g.skin + y.w) judge(z[0] - xyz(n) * n.w, bears(t.x));
    }
  } else if ((i -= g.n) < g.clothEdges) { int2 e = g.edge[i]; if (!(openPart(g.clothFaces + i) & 2) && !lifted(e.x) && !lifted(e.y)) judge((xyz(g.spot[e.x]) + xyz(g.spot[e.y])) * .5f, bears(e.x)); }
  else if ((i -= g.clothEdges) < g.clothFaces) { int3 t = g.face[i]; if (!(openPart(i) & 2) && !lifted(t.x) && !lifted(t.y) && !lifted(t.z)) judge((xyz(g.spot[t.x]) + xyz(g.spot[t.y]) + xyz(g.spot[t.z])) * (1 / 3.f), bears(t.x)); }
}
KERNEL(caught, (int), (i, 0))
// What has given way stays soft as long as another part has taken its place.
F void stays_(int i, int) {
  if ((i += g.clothFaces) >= g.faces) return;
  int3 t = g.face[i];
  if (g.kind[t.x] && g.kind[t.y] && g.kind[t.z])
    for (int j = 0; j < 3; j++) if (g.soft[at(t, j)] > 0) atomicMax(&g.tight[at(t, j)], 1);
}
KERNEL(stays, (int), (i, 0))

F float spare(float core, float d, float roomy) {
  // Thickness is held by force, and who is pressed below it is pushed back harder. All that is held here is not to cross.
  // Never more than a share of the layer in which contact pushes: who moves along with a body from further away comes that close.
  float a = d - core, layer = core;
  return min(core + max(.1f * min(a, layer), min(roomy * layer, .9f * a)), .8f * d);
}
// With how much force a pair that lies like this pushes, and through what layer.
struct Press { float layer, u, force; };
F Press press(int i, const HERE f3 *q, float d) {
  f4 r = g.pr[i];
  float layer = g.pc[i], m = 1; // the core is half of the reach, the layer the other
  if (int(r.w) & 2) {
    f3 z = cross(q[1] - q[0], q[3] - q[2]);
    float s = dot(z, z) / r.z;
    m = s >= 1 ? 1 : s * (2 - s);
  }
  return {layer, (d - g.pc[i]) / layer, m * r.y * g.push};
}
// Friction of a contact, by the fabrics and by the body's points there.
F float friction(int4 v, f4 w, bool edges, bool body) {
  f4 one = g.kin[v.x < g.c ? v.x : v.y];
  if (!body) {
    float other = g.kin[edges ? v.z : v.y].z;
    return g.kinds ? g.rubs[__float_as_int(one.z) * g.kinds + __float_as_int(other)] : one.z == other ? other : sqrtf(one.z * other);
  }
  float mu = 0, all = 0;
  for (int j = 0; j < 4; j++) if (at(v, j) >= g.c) { float a = fabsf(at(w, j)); mu += a * g.kin[at(v, j)].y, all += a; }
  return one.y * mu / all;
}
// Seams close in the time that things fall, by a parabola up and one down, and hold from then on.
F void ties_(int i, int from, float part) {
  if (i >= g.ties) return;
  int2 v = g.tieV[i];
  f4 k = g.tieK[i];
  float2 t = g.tieT[i];
  f3 u = thin(g.x0[v.x] - (v.y < 0 ? g.goal[v.x] : g.x0[v.y]));
  if (t.y > 0) {
    float at = g.clock + part * g.frame; // below 0 before time starts
    if (at >= 0 && norm(u) <= 2 * t.y) g.knot[i] = 1;
    float q = t.x > 0 && !g.knot[i] ? max(0.f, min(1.f, at / t.x)) : 1;
    k.w = max(t.y, k.w * (q < .5f ? 1 - 2 * q * q : 2 * (1 - q) * (1 - q)));
    if (g.knot[i]) k.z = 1e30f;
  }
  int o = v.y < 0 ? v.x : v.y;
  float calm = t.y > 0 ? 0 : t.x / g.now->h;
  i += from;
  g.tv[i] = make_int4(v.x, o, v.x, v.x), g.tw[i] = make_float4(1, v.y < 0 ? 0 : -1, 0, 0);
  g.tn[i] = make_float4(k.x, k.y, k.z, 2), g.tm[i] = g.tz[i] = make_float4(0, 0, 0, 0);
  g.tl[i] = make_float4(-1, k.w, 0, 0), g.ts[i] = four(u, v.y < 0 ? 0 : calm);
  if (v.y < 0 && calm > 0) {
    f3 c = thin(g.x0[v.x] - g.was[v.x]) * -calm;
    g.tn[i] = make_float4(k.x + calm, c.x, c.y, 2), g.tl[i].y = -1, g.ts[i].w = c.z;
  }
}
KERNEL(ties, (int from, float part), (i, from, part))
// Which way the body pushes at its corner or side `on`, of one or two points, when what it meets lies in direction `to` from there.
// Only away from its faces: whatever leads along one of them would be a wall in it, for things that come along it too. A side that
// lies in a plane pushes square to the plane, a sharp one anywhere between its two faces. own: the face that is met, or none.
F f3 facing(const HERE int *on, int k, f3 to, int own, d3 o) {
  f3 a = thin(g.x0[on[0]] - o), along = k > 1 ? unit(thin(g.x0[on[1]] - o) - a) : zero(), v = to, mean = zero();
  float worst = 0;
  for (int pass = 0; pass < 4; pass++) {
    worst = 0;
    for (int e = g.fs[on[0]]; e < g.fs[on[0] + 1]; e++) {
      int3 t = g.face[g.fc[e]];
      if (k > 1 && t.x != on[1] && t.y != on[1] && t.z != on[1]) continue;
      if (!pass) {
        f3 z = unit(cross(thin(g.x0[t.y] - g.x0[t.x]), thin(g.x0[t.z] - g.x0[t.x])));
        mean += dot(z, to) < 0 ? -z : z;
      }
      for (int j = 0; j < 3; j++) {
        int p = at(t, j);
        if (p == on[0] || k > 1 && p == on[1]) continue;
        f3 in = thin(g.x0[p] - o) - a;
        in = unit(in - along * dot(in, along));
        float s = dot(in, v);
        if (s > 0) v -= in * s, worst = max(worst, s);
      }
    }
    if (!(worst > 0)) break;
  }
  if (worst <= 1e-3f * norm(v) && dot(v, to) > 0) return unit(v);
  if (own >= 0) { // faces that rise from here: the one that is met, or between them
    int3 t = g.face[own];
    mean = cross(thin(g.x0[t.y] - g.x0[t.x]), thin(g.x0[t.z] - g.x0[t.x]));
    if (dot(mean, to) < 0) mean = -mean;
  }
  return norm(mean) > 0 ? unit(mean) : to;
}
// The same for a pair with weights w and its closest places in direction n.
F f3 push(int4 v, bool edges, const HERE float *w, f3 n, d3 o) {
  int m = edges ? 2 : 1, all[4] = {v.x, v.y, v.z, v.w}, side = v.x < g.c, on[3], k = 0, own = -1;
  for (int j = side ? m : 0; j < (side ? 4 : m); j++) if (w[j] != 0) on[k++] = all[j];
  if (k > 2) return n;
  if (!edges && side) for (int e = g.fs[v.y]; e < g.fs[v.y + 1]; e++) {
    int3 t = g.face[g.fc[e]];
    if (t.x == v.y && t.y == v.z && t.z == v.w) own = g.fc[e];
  }
  f3 z = facing(on, k, n * (side ? 1.f : -1.f), own, o);
  return side ? z : -z;
}
// Cloth that begins closer to other cloth than both are thick: the thickness grows out of the room that is there, over the first
// frame, and is all there at its end. All of it at once would throw them, or press so hard that no step finds a balance.
F void crammed_(int i, int pairs) {
  if (i >= pairs) return;
  int4 v = g.pv[i];
  f3 q[4]; float w[4];
  for (int j = 0; j < 4; j++) q[j] = thin(g.x[at(v, j)] - g.x[v.x]);
  float share = nearest(q, int(g.pr[i].w) & 2, w).w / g.pr[i].x;
  if (int(g.pr[i].w) & 1) { // from a body it is pushed at once, but gets no speed from that, see finish_
    if (share < 1) for (int j = 0; j < 4; j++) atomicMax(&g.cram[at(v, j)], 1);
    return;
  }
  if (share < .8f) for (int j = 0; j < 4; j++) atomicMax(&g.cram[at(v, j)], int(1e6f * (1 - max(share / .8f, .01f))));
}
KERNEL(crammed, (int pairs), (i, pairs))
F float grown(int i, float share) {
  if (!g.newly || int(g.pr[i].w) & 1) return 1;
  int4 v = g.pv[i];
  return 1 - 1e-6f * max(max(g.cram[v.x], g.cram[v.y]), max(g.cram[v.z], g.cram[v.w])) * (1 - share) * (1 - share);
}
// How each pair is placed as the step starts. Those that may touch in it are listed. share: of the frame that is over.
F void place_(int i, int pairs, int list, float share) {
  if (i >= pairs) return;
  int4 v = g.pv[i];
  f4 r = g.pr[i];
  bool edges = int(r.w) & 2;
  d3 o = g.x0[v.x];
  f3 q[4]; float w[4];
  for (int j = 0; j < 4; j++) q[j] = thin(g.x0[at(v, j)] - o);
  f4 n = nearest(q, edges, w);
  g.pn[i] = n;
  float d = n.w, reach = r.x * grown(i, share), core = .5f * reach;
  g.pc[i] = core;
  if (!list) return;
  float a = 0, b = 0;
  for (int j = 0; j < 4; j++) {
    float l = g.d0[at(v, j)].w;
    if (j < (edges ? 2 : 1)) a = max(a, l); else b = max(b, l);
  }
  if (!(d < reach + 2 * (a + b) + 2 * g.spare)) return;
  g.cand[atomicAdd(&g.count[6], 1)] = i;
  if (!(d > 0)) return;
  // It can only press if the two sides come together within this step. What they do together brings them no closer.
  f3 apart = zero();
  for (int j = 0; j < 4; j++) apart += xyz(g.d0[at(v, j)]) * w[j];
  if (!(d < reach + 2 * norm(apart) + 2e-4f)) return;
  if (!(press(i, q, d).force > 0)) return;
  int k = atomicAdd(&g.count[1], 1);
  if (k < g.maxTouch) g.pick[k] = i;
}
KERNEL(place, (int pairs, int list, float share), (i, pairs, list, share))
// Whoever finds a touch first writes it down first, and that is another one each time. So that the same bake adds up in the
// same order and gives the same cloth again, touches are numbered by their points: each counts who comes before it at its first.
F void owners_(int i, int touches) { if (i < touches) atomicAdd(&g.cnt[g.pv[g.pick[i]].x], 1); }
KERNEL(owners, (int touches), (i, touches))
F void ownersFill_(int i, int touches) { if (i < touches) g.order[atomicAdd(&g.cnt[g.pv[g.pick[i]].x], 1)] = g.pick[i]; }
KERNEL(ownersFill, (int touches), (i, touches))
F bool sooner(int4 a, float ka, int4 b, float kb) { return a.y != b.y ? a.y < b.y : a.z != b.z ? a.z < b.z : a.w != b.w ? a.w < b.w : ka < kb; }
F void touchUp_(int e, int touches) {
  if (e >= touches) return;
  int i = g.order[e];
  int4 v = g.pv[i];
  bool edges = int(g.pr[i].w) & 2, body = int(g.pr[i].w) & 1;
  int k = g.from[v.x];
  for (int o = g.from[v.x], end = g.from[v.x + 1]; o < end; o++) if (o != e && sooner(g.pv[g.order[o]], g.pr[g.order[o]].w, v, g.pr[i].w)) k++;
  d3 o = g.x0[v.x];
  f3 q[4]; float w[4];
  for (int j = 0; j < 4; j++) q[j] = thin(g.x0[at(v, j)] - o);
  f4 n = nearest(q, edges, w);
  auto [layer, u, force] = press(i, q, n.w);
  if (body) n = four(push(v, edges, w, xyz(n), o), n.w);
  int one = v.x < g.c ? v.x : v.y;
  float soft = 2 * sqrtf(g.laden[one] / (body ? 1 : 2) * layer / g.push) / g.now->h;
  f3 slip = zero();
  for (int j = 0; j < 4; j++) slip += thin(g.x0[at(v, j)] - g.origin[at(v, j)]) * w[j];
  u64 own = g.tkey[k] = name(v, edges);
  for (unsigned s = unsigned(own) % g.stuckSize; g.stuckKey[2 * s]; s = (s + 1) % g.stuckSize)
    if (g.stuckKey[2 * s] == lower(own) && g.stuckKey[2 * s + 1] == unsigned(own >> 32)) { slip += xyz(g.stuckAt[s]) * g.now->eps; break; }
  g.tv[k] = v, g.tw[k] = make_float4(w[0], w[1], w[2], w[3]);
  g.tn[k] = make_float4(n.x, n.y, n.z, u), g.tm[k] = make_float4(n.x, n.y, n.z, friction(v, g.tw[k], edges, body));
  g.tz[k] = make_float4(0, 0, 0, 0);
  g.tl[k] = make_float4(layer, force, max(min(.3f * u, .1f), .003f), soft), g.ts[k] = four(slip, min(1.f, u));
}
KERNEL(touchUp, (int touches), (i, touches))
// Friction is a spring before it slides. One that began anew in each step would give a little in each, and cloth that
// hangs on friction, or is pressed out of a closing fold, would creep for ever. So a pair hands on how far it has given.
F void stick_(int i, int touches) {
  if (i >= touches) return;
  TAKEN(i, -1);
  Touch t = touch(i);
  if (t.layer < 0 || !(t.rub > 0)) return;
  int4 v = g.tv[i]; f4 w = g.tw[i];
  f3 gone = zero(); // really: moves may have been cut
  for (int j = 0; j < 4; j++) if (at(w, j) != 0) gone += thin(g.x[at(v, j)] - g.x0[at(v, j)]) * at(w, j);
  f3 u = gone + t.slip;
  u -= t.m * dot(u, t.m);
  u = u * (1 / max(norm(u), g.now->eps));
  u64 k = g.tkey[i];
  // No two touches have one name, so a place is free or another's, also where half of the name is the same.
  for (unsigned s = unsigned(k) % g.stuckSize;; s = (s + 1) % g.stuckSize)
    if (!atomicCAS(&g.stuckKey[2 * s], 0u, lower(k))) { g.stuckKey[2 * s + 1] = unsigned(k >> 32), g.stuckAt[s] = four(u, 0); TAKEN(i, s); return; }
}
KERNEL(stick, (int touches), (i, touches))
// From points to their touches.
F void tally_(int i, int touches) {
  if (i >= touches) return;
  int4 v = g.tv[i]; f4 w = g.tw[i];
  bool here = false, there = false; // skin of solids on both sides
  for (int j = 0; j < 4; j++) if (at(w, j) != 0) {
    atomicAdd(&g.cnt[at(v, j)], 1);
    if (g.hangs && at(v, j) < g.worn && g.upFrom[at(v, j)] < g.upFrom[at(v, j) + 1]) (at(w, j) > 0 ? here : there) = true;
  }
  if (here && there) g.count[11] = 1;
}
KERNEL(tally, (int touches), (i, touches))
#ifndef __METAL_VERSION__
extern "C" __global__ void tallyBlocks() {
  __shared__ int sh[256];
  ITEM
  sh[threadIdx.x] = i < g.n ? g.cnt[i] : 0;
  __syncthreads();
  if (threadIdx.x == 0) { int s = 0; for (int k = 0; k < 256; k++) s += sh[k]; g.blockCount[blockIdx.x] = s; }
}
extern "C" __global__ void tallyStarts() {
  __shared__ int sh[256]; __shared__ int before;
  ITEM
  if (threadIdx.x == 0) { int s = 0; for (unsigned k = 0; k < blockIdx.x; k++) s += g.blockCount[k]; before = s; }
  int mine = i < g.n ? g.cnt[i] : 0;
  sh[threadIdx.x] = mine;
  __syncthreads();
  int s = before;
  for (int k = 0; k < threadIdx.x; k++) s += sh[k];
  if (i < g.n) g.from[i] = s, g.cnt[i] = s;
  if (i == g.n - 1) g.from[g.n] = s + mine;
}
#endif
// A touch and which of its four points: 4 t + j.
F void tallyFill_(int i, int touches) {
  if (i >= touches) return;
  int4 v = g.tv[i]; f4 w = g.tw[i];
  for (int j = 0; j < 4; j++) if (at(w, j) != 0) { int k = atomicAdd(&g.cnt[at(v, j)], 1); if (k < g.maxIn) g.loose[k] = 4 * i + j; }
}
KERNEL(tallyFill, (int touches), (i, touches))
F Part partOf(int q) { return {q >> 2, at(g.tw[q >> 2], q & 3)}; }
// And each point's touches by their numbers. A triangle of the body can have all of the cloth on it, so nobody asks its whole row:
// runs of so many are put in order first,
F void settle_(int e, int run) {
  if (e >= g.from[g.n]) return;
  int q = g.loose[e], p = at(g.tv[q >> 2], q & 3), a = g.from[p], b = g.from[p + 1];
  int k = e - (e - a) % run;
  for (int o = k, end = min(k + run, b); o < end; o++) k += g.loose[o] < q;
  g.sorted[k] = q;
  if (b - a <= run) g.in[k] = partOf(q);
}
KERNEL(settle, (int run), (i, run))
// then WAYS of them made one, until the row is through: everybody finds their place among the others by halving.
F void merge_(int e, int run, int back) {
  if (e >= g.from[g.n]) return;
  const THERE int *was = back ? g.sorted : g.loose;
  THERE int *to = back ? g.loose : g.sorted;
  int q = was[e], p = at(g.tv[q >> 2], q & 3), a = g.from[p], b = g.from[p + 1];
  if (b - a <= run) return;
  int first = e - (e - a) % (run * WAYS), own = e - (e - a) % run, k = first + e - own;
  for (int o = first, end = min(first + run * WAYS, b); o < end; o += run) if (o != own) {
    int lo = o, hi = min(o + run, b);
    while (lo < hi) { int m = (lo + hi) / 2; if (was[m] < q) lo = m + 1; else hi = m; }
    k += lo - o;
  }
  to[k] = q;
  if (b - a <= run * WAYS) g.in[k] = partOf(q);
}
KERNEL(merge, (int run, int back), (i, run, back))
// Friction acts across the mean direction of the forces around: a sum of f n n' on every point.
F void rubs(HERE S3 &s, int from, int end, int sub) {
  for (int k = from + 16 * sub; k < end; k += 16 * TEAM) {
    Part q[16]; f4 n[16], l[16];
#pragma unroll
    for (int z = 0; z < 16; z++) q[z] = load(g.in + min(k + z, end - 1));
#pragma unroll
    for (int z = 0; z < 16; z++) n[z] = g.tn[q[z].t], l[z] = g.tl[q[z].t];
#pragma unroll
    for (int z = 0; z < 16; z++) if (k + z < end) add(s, xyz(n[z]), fabsf(q[z].w) * presses(n[z].w, l[z].y, l[z].z));
  }
}
// Of rows that are too long for one team, BUNCH after BUNCH is added up before.
F void bunches_(int b, int sub, int) {
  int k = b * BUNCH, end = k + BUNCH;
  if (end > g.from[g.n]) return;
  int4 v = g.tv[load(g.in + k).t];
  bool all = false; // of one long row
  for (int j = 0; j < 4; j++) { int from = g.from[at(v, j)], to = g.from[at(v, j) + 1]; all |= from <= k && end <= to && to - from > LONG; }
  if (!all) return;
  S3 s = {0, 0, 0, 0, 0, 0};
  rubs(s, k, end, sub), s = team(s);
  if (sub) return;
  g.bunch0[b] = make_float3(s.xx, s.xy, s.xz), g.bunch1[b] = make_float3(s.yy, s.yz, s.zz);
}
TEAMED(bunches, (int), (i, sub, 0))
F void rubPoints_(int i, int sub, int) {
  if (i >= g.n) return;
  S3 s = {0, 0, 0, 0, 0, 0};
  int from = g.from[i], end = g.from[i + 1];
  if (end - from > LONG) {
    int a = (from + BUNCH - 1) / BUNCH, b = end / BUNCH;
    rubs(s, from, a * BUNCH, sub), rubs(s, b * BUNCH, end, sub);
    for (int k = a + sub; k < b; k += TEAM) { f3 p = g.bunch0[k], q = g.bunch1[k]; s.xx += p.x, s.xy += p.y, s.xz += p.z, s.yy += q.x, s.yz += q.y, s.zz += q.z; }
  } else
    rubs(s, from, end, sub);
  s = team(s);
  if (sub) return;
  g.fr0[i] = make_float3(s.xx, s.xy, s.xz), g.fr1[i] = make_float3(s.yy, s.yz, s.zz);
}
TEAMED(rubPoints, (int), (i, sub, 0))
#define WHOLE 1.00044989879553f
F float corner(f4 b, int k, bool weft) { return weft ? (k == 0 ? b.z : k == 1 ? b.w : -b.z - b.w) : (k == 0 ? b.x : k == 1 ? b.y : -b.x - b.y); }
// What a triangle's threads pull with, by their directions, and across them.
F f4 tensed(int i) {
  int4 t = g.sheet[i];
  f4 q = g.tq[i], o = g.stuff[i];
  float2 a = g.pull[t.x], b = g.pull[t.y], c = g.pull[t.z];
  return make_float4((o.x * q.x + (a.x + b.x + c.x) / 3) / (q.x + WHOLE), (o.y * q.y + (a.y + b.y + c.y) / 3) / (q.y + WHOLE), o.w * q.z, 0);
}
// How hard the threads around a point are pulled beyond what they were as drawn, as a share of what they could bear.
F float strain(int i) {
  if (!(g.mass[i] > 0) || !(g.cs[i + 1] > g.cs[i])) return 0;
  Law l = lawOf(i);
  float2 e = g.eNow[i], f = g.pull[i];
  return max(f.x + l.own[0] * e.x, f.y + l.own[1] * e.y) * g.point[i] / (g.mass[i] * g.strong) - g.drawn[i];
}
// The share of its grip across n that a point needs to stay where its own threads don't want it, at most 1.
F float clings(int i, f3 n, float mu) {
  f3 s = zero();
  for (int k = g.cs[i], end = g.cs[i + 1]; k < end; k++) {
    int code = g.cc[k], t = code >> 7;
    f4 b = g.bb[t], r = tensed(t);
    f3 u = xyz(g.tu[t]), v = xyz(g.tv_[t]);
    s += ((u * r.x + v * r.z) * corner(b, code & 3, false) + (v * r.y + u * r.z) * corner(b, code & 3, true)) * g.stuff[t].z;
  }
  float grip = mu * (g.fr0[i].x + g.fr1[i].x + g.fr1[i].z), pull = norm(s - n * dot(s, n));
  return pull < grip ? pull / grip : 1;
}
F void rubTouches_(int i, int touches) {
  if (i >= touches) return;
  f4 n = g.tn[i], m = g.tm[i];
  float f = presses(n.w, g.tl[i].y, g.tl[i].z);
  if (f > 0) {
    int4 v = g.tv[i]; f4 w = g.tw[i];
    f3 a = zero();
    for (int j = 0; j < 4; j++) {
      f3 p = g.fr0[at(v, j)], q = g.fr1[at(v, j)];
      a += mul(S3{p.x, p.y, p.z, q.x, q.y, q.z}, xyz(n)) * fabsf(at(w, j));
    }
    a = unit(a);
    float rub = m.w * f * max(0.f, dot(a, xyz(n)));
    // Cloth that is pulled hard and held out against that by this very contact slips off it.
    float firm = 1;
    for (int j = 0; j < 4; j++) if (int p = at(v, j); at(w, j) != 0 && p < g.c)
      if (float hard = strain(p); hard > .5f) firm = min(firm, 2 - 2 * hard * clings(p, a, m.w));
    rub *= max(firm, 0.f);
    m = four(a, rub);
  } else
    m.w = 0;
  g.tm[i] = m;
}
KERNEL(rubTouches, (int touches), (i, touches))

// ---- how far each point may go
F void lowerTo(int v, float t) { atomicMin(&g.allowNew[v], __float_as_uint(ASK(t))); }
F float allowed(int v) { return __uint_as_float(g.allow[v]); }
F bool apart(const HERE d3 *a, const HERE d3 *u, bool edges, double margin) {
  int k = edges ? 2 : 1;
  const int parts = 4096;
  for (int at = 0, step = parts; at < parts;) {
    double s0 = double(at) / parts, s1 = double(at + step) / parts, m = (s0 + s1) / 2;
    d3 o = a[0] + u[0] * m;
    f3 q[4]; float w[4];
    for (int j = 0; j < 4; j++) q[j] = thin(a[j] + u[j] * m - o);
    d3 n = wide(xyz(nearest(q, edges, w)));
    double lo0 = 1e30, hi0 = -1e30, lo1 = 1e30, hi1 = -1e30, l = sqrt(dot(n, n));
    for (int j = 0; j < 4; j++) {
      double e0 = dot(n, a[j] + u[j] * s0), e1 = dot(n, a[j] + u[j] * s1);
      if (j < k) lo0 = min(lo0, e0), lo1 = min(lo1, e1); else hi0 = max(hi0, e0), hi1 = max(hi1, e1);
    }
    if (l > .5 && lo0 - hi0 >= margin * l && lo1 - hi1 >= margin * l) {
      at += step;
      while (step < parts && at % (2 * step) == 0) step *= 2;
    } else if (step == 1) return false;
    else step /= 2;
  }
  return true;
}
F void shortenPair(int i, float roomy, int all, int still) {
  int4 v = g.pv[i];
  f4 n4 = g.pn[i];
  bool edges = int(g.pr[i].w) & 2;
  float keepf = max(spare(g.pc[i], n4.w, roomy), min(n4.w, 1e-6f)), far0 = 0, far1 = 0;
  int k = edges ? 2 : 1;
  f3 df[4];
  for (int j = 0; j < 4; j++) {
    df[j] = xyz(g.d[at(v, j)]);
    float l = norm(df[j]);
    if (j < k) far0 = max(far0, l); else far1 = max(far1, l);
  }
  if (!((far0 + far1) * 1.00001f > ASK(n4.w - keepf))) return;
  NEEDY(i); // the same ones in every round
  d3 o = g.x0[v.x];
  float t[4];
  { // most are far from it, and single numbers tell
    float near0 = 1e30f, near1 = -1e30f, size = 0;
    for (int j = 0; j < 4; j++) {
      t[j] = allowed(at(v, j));
      f3 e = thin(g.x0[at(v, j)] - o) + df[j] * t[j];
      float s = dot(xyz(n4), e);
      size = max(size, norm(e));
      if (j < k) near0 = min(near0, s); else near1 = max(near1, s);
    }
    if (near0 - near1 >= keepf + 1e-6f * size) return;
  }
  double keep = keepf;
  d3 n = wide(xyz(n4)), a[4], u[4];
  double a0 = 1e30, b0 = -1e30, a1 = 1e30, b1 = -1e30;
  bool fa = false, fb = false;
  for (int j = 0; j < 4; j++) {
    int p = at(v, j);
    a[j] = g.x0[p] - o, u[j] = wide(df[j]) * double(t[j]);
    double s = dot(n, a[j]), e = s + dot(n, u[j]);
    if (j < k) a0 = min(a0, s), a1 = min(a1, e), fa |= g.held[p]; else b0 = max(b0, s), b1 = max(b1, e), fb |= g.held[p];
  }
  if (a1 - b1 >= keep * (1 - 1e-6)) return;
  // Within a micrometre nobody comes closer. Rounding is as large as such a gap, so whoever stays or goes apart is right.
  bool rests = true;
  for (int j = 0; j < 4; j++) rests &= dot(u[j], u[j]) == 0;
  if (rests || a0 > b0 && a1 - b1 >= a0 - b0) return;
  if (apart(a, u, edges, keep * (1 - 1e-6))) return;
  atomicAdd(&g.count[2], 1);
  if (still == 2) {
    printf("STUCK %s %d %d %d %d gap %.4g um keep %.4g reach %.4g core %.4g, gaps along n %.4g -> %.4g um all %d\n", edges ? "edges" : "point", v.x, v.y, v.z, v.w, n4.w * 1e6, keep * 1e6, g.pr[i].x * 1e6, g.pc[i] * 1e6, (a0 - b0) * 1e6, (a1 - b1) * 1e6, all);
    for (int j = 0; j < 4; j++) printf("   of %d: wants %.4g um, along n %.4g, may %.6g, held %d\n", at(v, j), norm(df[j]) * 1e6, dot(n, wide(df[j])) * 1e6, t[j], int(g.held[at(v, j)]));
  }
  double half = keep / 2, ca = a0 - a1, cb = b1 - b0, gap = n4.w;
  double s = ca <= 0 ? a1 - half : cb <= 0 ? b1 + half : fa != fb ? (fa ? a1 - half : b1 + half) : b0 + half + (gap - keep) * cb / (ca + cb);
  s = min(max(s, b0 + half), a0 - half);
  if (still) s = (a0 + b0) / 2;
  bool changed = false;
  for (int j = 0; j < 4; j++) {
    double side = j < k ? 1 : -1, from = side * (dot(n, a[j]) - s) - half, move = side * dot(n, wide(df[j]));
    if (move < 0 && from + move * t[j] < 0) {
      float q = float(max(0., from / -move) * (1 - 1e-6));
      if (q < t[j]) lowerTo(at(v, j), q), changed = true;
    }
  }
#ifdef SHOWCUT
  if (changed && roomy < .1f) printf("CUT %s %d %d %d %d gap %.4g keep %.4g reach %.4g um, along n %.4g -> %.4g, wants %.4g %.4g %.4g %.4g um, along n %.4g %.4g %.4g %.4g, held %d%d%d%d\n", edges ? "edges" : "point", v.x, v.y, v.z, v.w, n4.w * 1e6, keep * 1e6, g.pr[i].x * 1e6, (a0 - b0) * 1e6, (a1 - b1) * 1e6,
    norm(df[0]) * 1e6, norm(df[1]) * 1e6, norm(df[2]) * 1e6, norm(df[3]) * 1e6, dot(n, wide(df[0])) * 1e6, dot(n, wide(df[1])) * 1e6, dot(n, wide(df[2])) * 1e6, dot(n, wide(df[3])) * 1e6, int(g.held[v.x]), int(g.held[v.y]), int(g.held[v.z]), int(g.held[v.w]));
#endif
}
F void shorten_(int i, int pairs, float roomy, int all, int still) {
  if (i < pairs) shortenPair(all ? i : g.cand[i], roomy, all, still);
}
KERNEL(shorten, (int pairs, float roomy, int all, int still), (i, pairs, roomy, all, still))
F void settleAllow_(int i, int start) {
  if (i >= g.n) return;
  g.allow[i] = g.allowNew[i];
  if (start == 1 && i < g.c && !g.held[i]) { // the pass starts there
    f3 m = xyz(g.d0[i]) * allowed(i);
    g.d[i] = four(m, 0);
  }
  if (start >= 2 && inner(i)) return;
  // Pairs that are no candidates stay apart as long as nobody goes further than this.
  if (start == 2 && norm(xyz(g.d[i])) > 1.99f * g.d0[i].w + .99f * g.spare) atomicAdd(&g.count[7], 1);
  // Skin of a solid is let off: it weighs nothing and always wants a little further into what it touches, its springs take it back in the next step.
  const bool skin = g.hangs && i < g.worn && !g.held[i] && g.upFrom[i] < g.upFrom[i + 1];
  if (start == 3 && !skin && norm(xyz(g.d[i])) * (1 - allowed(i)) > (g.held[i] ? 1e-6f : 5e-6f)) atomicAdd(&g.count[9], 1);
  if (start == 2 || start == 4) { // is what it wants still in the room that was searched? And what it gets?
    d3 e = g.x0[i] + wide(xyz(g.d[i]) * (start == 4 ? allowed(i) : 1) - g.drift[1] - g.drift[0]);
    f4 a = g.roomLo[i], b = g.roomHi[i];
    if (e.x < a.x || e.y < a.y || e.z < a.z || e.x > b.x || e.y > b.y || e.z > b.z) atomicAdd(&g.count[4], 1);
  }
}
KERNEL(settleAllow, (int start), (i, start))
// What is left undone is harmless where it is rough: its neighbours pull a point straight. What a whole piece of cloth has in
// common moves it as if it were free, and no single point shows it.
F void plots_(int p, int sub, int handed) { // whose points lie side by side: a team walks through them together
  if (p >= g.plots) return;
  f3 s = zero(); float m = 0, bulk = 0, held = 0;
  const int from = g.ps[p] + sub, to = g.ps[p + 1];
  for (int k = from; k < to; k += TEAM) {
    int i = g.pl[k];
    if (g.held[i]) continue;
    f4 r = g.res[i];
    if (handed && i < g.worn && g.upFrom[i] < g.upFrom[i + 1]) continue; // the corners have it
    s += xyz(r), m += g.mass[i], bulk += g.rated[i] * airOf(i), held += r.w;
  }
  s = team(s), m = team(m), bulk = team(bulk), held = team(held);
  // No point hands on more than .1 mm of its own (begin_). What that cuts off belongs to the plot, or weight would be lost.
  f3 all = m > 0 ? s * (1 / m) : zero(), cut = zero();
  float most = g.carry / (g.now->h * g.now->h);
  for (int k = from; k < to; k += TEAM) {
    int i = g.pl[k];
    if (g.held[i] || !(g.mass[i] > 0)) continue;
    f3 own = xyz(g.res[i]) * (1 / g.mass[i]) - all;
    cut += (own - within(own, most)) * g.mass[i];
  }
  cut = team(cut);
  if (sub) return;
  g.spill[p] = m > 0 ? four(cut * (1 / m), 0) : make_float4(0, 0, 0, 0);
  // The last number: what share of it is more than contacts can hold. Pushed ahead of what they hold, friction would have to
  // catch it again in every step, and cloth at rest on a slope would creep.
  g.smooth[p] = m > 0 ? four(s * (1 / m), max(0.f, 1 - held / (norm(s) + 1e-30f))) : make_float4(0, 0, 0, 0);
  if (norm(s) > max(g.carry * bulk * g.now->inert, g.losing * held)) atomicAdd(&g.count[10], 1);
}
TEAMED(plots, (int handed), (i, sub, handed))
// The skin of a solid weighs nothing, so the next step can't make up there for what this one leaves undone. Whoever carries it does.
F void handed_(int i, int) {
  if ((i += g.worn) >= g.c) return;
  f3 s = xyz(g.res[i]);
  for (int e = g.downFrom[i], end = g.downFrom[i + 1]; e < end; e++) {
    Part t = load(g.wearing + e);
    if (!g.held[t.t]) s += xyz(g.res[t.t]) * t.w;
  }
  g.res[i] = four(s, 0);
}
KERNEL(handed, (int), (i, 0))
// Sums over many points, exact in whatever order they come.
#define FINE 4503599627370496.
F void pour(THERE u64 *to, double v) { atomicAdd(to, (u64)(i64)(v * FINE)); }
F double poured(const THERE u64 *from) { return double((i64)*from) / FINE; }
// What pushes a point from outside in this step, m/s.
F f3 pushed(int i) {
  f3 a = make_float3(g.grav[0], g.grav[1], g.grav[2]), s = zero();
  if (g.fields) a += g.field[i];
  if (i < g.worn && g.mass[i] > 0) {
    if (g.thrusts) s += g.thrust[i];
    if (g.breezes) {
      f3 p = g.breeze0[i], q = g.breeze1[i];
      S3 wind = {p.x, p.y, p.z, q.x, q.y, q.z};
      s += mul(wind, make_float3(g.gust[0], g.gust[1], g.gust[2]) - g.v[i]) * g.now->h;
    }
    a += s * (1 / g.mass[i]);
  }
  return a * g.now->h;
}
// From `was` to `to`, but no faster than that push has made it, or the scene that carries it. What is too much is taken off on the way
// back to how it would go by the push alone.
F f3 urged(f3 was, f3 push, f3 to) {
  const float most = max(norm(was), g.brisk) + norm(push);
  if (!(norm(to) > most)) return to;
  f3 alone = was + push, off = to - alone;
  float all = dot(off, off), half = dot(alone, off), room = max(0.f, most * most - dot(alone, alone));
  return all > 0 ? alone + off * min(1.f, max(0.f, (sqrtf(half * half + all * room) - half) / all)) : to;
}
// Where a rest shape has jumped: how its whole piece goes, before this step, by the push and after it.
F void flocks_(int i, int) {
  if (i >= g.c || g.flock[i] < 0 || g.held[i]) return;
  f3 a[3] = {g.v[i], pushed(i), xyz(g.d[i]) * (allowed(i) / g.now->h)};
  for (int k = 0; k < 3; k++) {
    THERE u64 *to = g.herd + 9 * g.flock[i] + 3 * k;
    pour(to, a[k].x * g.share[i]), pour(to + 1, a[k].y * g.share[i]), pour(to + 2, a[k].z * g.share[i]);
  }
}
KERNEL(flocks, (int), (i, 0))
F f3 herdOf(int i, int k) { const THERE u64 *q = g.herd + 9 * g.flock[i] + 3 * k; return make_float3(float(poured(q)), float(poured(q + 1)), float(poured(q + 2))); }
F void finish_(int i, int last) {
  if (i >= g.n) return;
  double t = allowed(i);
  d3 x = g.x0[i] + wide(xyz(g.d[i])) * t;
  g.x[i] = x;
  f3 v = xyz(g.d[i]) * float(t / g.now->h);
  const bool calm = i < g.c && g.flocks && g.flock[i] >= 0;
  // A step that found no balance gives nobody more speed than it had or what pushes it has: that would grow from step to step. To
  // shrink is no motion of the cloth either and leaves no speed, nor does what of it is left at the end: that goes for how the piece
  // moves as a whole, and for how each point does within it. Point by point alone the piece would lose speed on the side that it draws in.
  // Nor does it to make room for each other where the scene begins closer than that.
  if (calm && !g.held[i]) {
    f3 was = herdOf(i, 0), push = herdOf(i, 1), all = herdOf(i, 2);
    v = urged(was, push, all) + urged(g.v[i] - was, pushed(i) - push, v - all);
  } else if (i < g.c && (last & 2 || g.newly && g.cram[i] > 0)) v = urged(g.v[i], pushed(i), v);
  g.v[i] = v;
  if (t < 1) atomicAdd(&g.count[5], 1);
  // What a step leaves undone the next one does. What a plot has left at the end of a frame goes along as speed.
  if (last == 1 && i < g.worn && !g.held[i] && !calm) g.v[i] += within(xyz(g.smooth[g.plot[i]]) * g.now->h, g.carry / g.now->h);
  if (i >= g.worn && i < g.c) {
    // A corner of a solid has it for itself: shared out in plots it would keep its push and lose its turn. It is written down, as speed, since the next
    // step may be tried and given up before it is taken, and what was left then is another thing. And it is all of it, unless the step found no
    // balance: at a light corner it is many times its weight, and a block of foam of 10 cm of which that was cut off turned by 8 degrees as it fell.
    const float h = g.now->h;
    f3 own = g.mass[i] > 0 && !g.held[i] ? xyz(g.res[i]) * (1 / g.mass[i]) : zero();
    g.owed[i - g.worn] = own = (last & 2 ? within(own, g.carry / (h * h)) : own) * h;
    if (last & 1 && !calm) g.v[i] += own;
  }
}
KERNEL(finish, (int last), (i, last))

// ---- elastic forces around x0 + d
F float lengthen(f3 w) { return sqrtf(dot(w, w) + 9e-4f); }
F d3 now(int i) { return g.x0[i] + wide(xyz(g.d[i])); }
// Places against a fixed middle, good enough for bending: forces of it are 1e-7 of the stiffness.
F void places_(int i, int) {
  if (i < g.c) g.near[i] = four(thin(now(i) - make_double3(g.centre[0], g.centre[1], g.centre[2])), 0);
}
KERNEL(places, (int), (i, 0))
F void strains_(int i, int) {
  if (i >= g.tris) return;
  int4 t = g.sheet[i];
  d3 o = now(t.x);
  f3 a = thin(now(t.y) - o), b = thin(now(t.z) - o);
  f4 w = g.bb[i];
  // Weights of the three corners sum to 0, so those of the second and third do for the sides from the first.
  f3 u = a * w.y - b * (w.x + w.y), s = a * w.w - b * (w.z + w.w);
  float l = lengthen(u), m = lengthen(s);
  g.tu[i] = four(u, l), g.tv_[i] = four(s, m);
  g.tq[i] = make_float4(l - WHOLE, m - WHOLE, dot(u, s), g.stuff[i].z);
}
KERNEL(strains, (int), (i, 0))
F void means_(int i, int) {
  if (i >= g.c) return;
  float a = 0, b = 0;
  for (int k = g.cs[i], end = g.cs[i + 1]; k < end; k += 8) {
    int t[8]; f4 q[8];
#pragma unroll
    for (int z = 0; z < 8; z++) t[z] = g.cc[min(k + z, end - 1)] >> 7;
#pragma unroll
    for (int z = 0; z < 8; z++) q[z] = g.tq[t[z]];
#pragma unroll
    for (int z = 0; z < 8; z++) { float r = k + z < end ? q[z].w : 0; a += r * q[z].x, b += r * q[z].y; }
  }
  a /= g.pArea[i], b /= g.pArea[i];
  float2 f, k; Law l = lawOf(i);
  tense(l, 0, a, f.x, k.x), tense(l, 1, b, f.y, k.y);
  g.eNow[i] = make_float2(a, b), g.pull[i] = f;
}
KERNEL(means, (int), (i, 0))
// All that the matrix knows of a triangle, seen from one of its corners: 48 bytes, asked for a hundred times and more.
// U and V are its two threads as they lie, w and f the weights of this corner and of the two after it.
struct Weave { int next, last; f3 U, V; float cu, cv, shear, s0, s1, turn, lu, lv, w, f, wn, fn, wl, fl; };
F Weave weave(int code) {
  int n = code >> 7, me = code & 3;
  int4 A = g.packs[3 * n], B = g.packs[3 * n + 1], C = g.packs[3 * n + 2];
  float m = power(int((unsigned(A.x) >> 27) | (unsigned(A.y) >> 27 & 7) << 5) << 24 >> 24), l = power(int((unsigned(A.z) >> 27) | (unsigned(A.y) >> 30) << 5) << 25 >> 25);
  int a = A.x & 0x7ffffff, b = A.y & 0x7ffffff, c = A.z & 0x7ffffff;
  float w0 = low(C.z), w1 = high(C.z), w2 = -w0 - w1, f0 = low(C.w), f1 = high(C.w), f2 = -f0 - f1;
  Weave t;
  t.next = me == 0 ? b : me == 1 ? c : a, t.last = me == 0 ? c : me == 1 ? a : b;
  t.w = me == 0 ? w0 : me == 1 ? w1 : w2, t.wn = me == 0 ? w1 : me == 1 ? w2 : w0, t.wl = me == 0 ? w2 : me == 1 ? w0 : w1;
  t.f = me == 0 ? f0 : me == 1 ? f1 : f2, t.fn = me == 0 ? f1 : me == 1 ? f2 : f0, t.fl = me == 0 ? f2 : me == 1 ? f0 : f1;
  t.U = make_float3(low(A.w), high(A.w), low(B.x)) * (1 / 16384.f), t.V = make_float3(high(B.x), low(B.y), high(B.y)) * (1 / 16384.f);
  t.cu = low(B.z) * m, t.cv = high(B.z) * m, t.shear = low(B.w) * m, t.s0 = high(B.w) * m, t.s1 = low(C.x) * m, t.turn = high(C.x) * m;
  t.lu = low(C.y) * l, t.lv = high(C.y) * l;
  return t;
}
F void pack(int i, f3 u, f3 v, float lu, float lv, f4 q, f4 st) {
  struct Pack { int t[3]; short u[6], c[6], l[2], w[4]; } P;
  int4 t = g.sheet[i]; f4 b = g.bb[i];
  const float U[6] = {u.x, u.y, u.z, v.x, v.y, v.z}, w[4] = {b.x, b.y, b.z, b.w};
  for (int k = 0; k < 6; k++) P.u[k] = short(rintf(max(-32767.f, min(32767.f, U[k] * 16384)))); // threads up to twice their length
  float W = power(closed(w, 4, P.w)), ar = st.z * W, all = ar * W, half = fabsf(q.z) / 2, s0 = max(0.f, q.x), s1 = max(0.f, q.y);
  const float c[6] = {(st.x - s0) * lu * lu * all, (st.y - s1) * lv * lv * all, st.w * all, (s0 + half) * all, (s1 + half) * all, (q.z > 0 ? q.z - half : q.z + half) * all}, l[2] = {ar * lu, ar * lv};
  int m = closed(c, 6, P.c), e = closed(l, 2, P.l);
  P.t[0] = t.x | (m & 31) << 27, P.t[1] = t.y | (m >> 5 & 7) << 27 | (e >> 5 & 3) << 30, P.t[2] = t.z | (e & 31) << 27;
  for (int k = 0; k < 3; k++) g.packs[3 * i + k] = ((HERE int4 *)&P)[k];
}
F void tensions_(int i, int) { // of the triangles, and where they were drawn curved
  if (i < g.tris) {
    f4 r = tensed(i), o = g.stuff[i], U = g.tu[i], V = g.tv_[i];
    f3 u = xyz(U), v = xyz(V);
    g.tf[2 * i] = four((u * r.x + v * r.z) * o.z, 0), g.tf[2 * i + 1] = four((v * r.y + u * r.z) * o.z, 0);
    pack(i, u, v, 1 / U.w, 1 / V.w, r, o);
    return;
  }
  i -= g.tris;
  if (i >= g.curved) return;
  // The rest curvature turns with the triangle: of each of its points three numbers, how much it is pushed along the
  // triangle's axes. And the triangle is turned towards the curvature it has.
  int4 t = g.sheet[g.vt[i]];
  f3 o = xyz(g.near[t.x]), a = xyz(g.near[t.y]) - o, c = xyz(g.near[t.z]) - o, nn = cross(a, c);
  float twice = norm(nn), la = norm(a);
  nn = nn * (1 / twice);
  f3 e1 = a * (1 / la), e2 = cross(nn, e1), torque = zero();
  for (int q = g.vs[i], m = g.vs[i + 1]; q < m; q += 4) { // filled up to fours with 0
    f4 r[4], x[4];
#pragma unroll
    for (int z = 0; z < 4; z++) r[z] = g.vrow[q + z];
#pragma unroll
    for (int z = 0; z < 4; z++) x[z] = g.near[__float_as_int(r[z].w)];
#pragma unroll
    for (int z = 0; z < 4; z++) torque += cross(e1 * r[z].x + e2 * r[z].y + nn * r[z].z, xyz(x[z]) - o);
  }
  float hc = twice / la, s1 = dot(c, e1) / la, t1 = dot(torque, e1), t2 = dot(torque, e2), tn = dot(torque, nn);
  g.vturn[3 * i] = four(e1, -t2 / la - t1 * s1 / hc), g.vturn[3 * i + 1] = four(e2, tn / la), g.vturn[3 * i + 2] = four(nn, t1 / hc);
}
KERNEL(tensions, (int), (i, 0))
F void volumes_(int i, int) {
  if (i >= g.tris + g.hems) return;
  int4 t = i < g.tris ? g.sheet[i] : g.hem[i - g.tris];
  d3 a = wide(xyz(g.near[t.x])), b = wide(xyz(g.near[t.y])), c = wide(xyz(g.near[t.z]));
  int k = i < g.tris ? g.bagOf[i] : t.w;
  pour(&g.volume[k], g.bag[k].x * (a.x * (b.y * c.z - b.z * c.y) + a.y * (b.z * c.x - b.x * c.z) + a.z * (b.x * c.y - b.y * c.x)) / 6);
}
KERNEL(volumes, (int), (i, 0))
// Volume per move of this point, and how the pressure answers to it.
F f3 swelling(int i) {
  int b = g.bagAt[i];
  f3 s = zero();
  for (int k = g.cs[i]; k < g.cs[i + 1]; k++) {
    int code = g.cc[k], a = code & 3;
    int4 t = g.sheet[code >> 7];
    f3 o = xyz(g.near[at(t, a)]);
    s += cross(xyz(g.near[at(t, (a + 1) % 3)]) - o, xyz(g.near[at(t, (a + 2) % 3)]) - o);
  }
  for (int k = g.hems ? g.hemFrom[i] : 0, end = g.hems ? g.hemFrom[i + 1] : 0; k < end; k++) {
    int a = g.hemAt[k] & 3;
    int4 t = g.hem[g.hemAt[k] >> 2];
    if (t.w != b) break; // not all of its seams are closed
    f3 o = xyz(g.near[at(t, a)]);
    s += cross(xyz(g.near[at(t, (a + 1) % 3)]) - o, xyz(g.near[at(t, (a + 2) % 3)]) - o);
  }
  s = s * (g.bag[b].x / 6);
  float press = g.bag[b].z, outside = g.bag[b].w, firm = 0;
  if (g.bag[b].y > 0) { // what fills it keeps its temperature
    double v = poured(&g.volume[b]), all = (double(outside) + press) * g.bag[b].y / v;
    press = float(all - outside), firm = float(all / v);
  }
  g.swell[i] = four(s, firm);
  return s * press;
}

// ---- solids, the law of inside.h in single precision. A change of shape is kept by columns.
struct Shape { f3 a, b, c; };
F f3 slopeAt(f3 u, int k, float s) {
  float x = k & 1 ? u.x : 1 - u.x, y = k & 2 ? u.y : 1 - u.y, z = k & 4 ? u.z : 1 - u.z;
  return make_float3((k & 1 ? s : -s) * y * z, (k & 2 ? s : -s) * x * z, (k & 4 ? s : -s) * x * y);
}
F float shareAt(f3 u, int k) { return (k & 1 ? u.x : 1 - u.x) * (k & 2 ? u.y : 1 - u.y) * (k & 4 ? u.z : 1 - u.z); }
F void grow(HERE Shape &f, f3 x, f3 b) { f.a += x * b.x, f.b += x * b.y, f.c += x * b.z; }
F f3 times(const HERE Shape &f, f3 b) { return f.a * b.x + f.b * b.y + f.c * b.z; }
OPERATOR Shape operator*(const HERE Shape &f, float s) { return {f.a * s, f.b * s, f.c * s}; }
OPERATOR void operator+=(HERE Shape &f, const HERE Shape &g) { f.a += g.a, f.b += g.b, f.c += g.c; }
OPERATOR Shape operator+(Shape f, const HERE Shape &g) { f += g; return f; }
F Shape team(const HERE Shape &f) { return {team(f.a), team(f.b), team(f.c)}; }
F Shape cofactor(const HERE Shape &f) { return {cross(f.b, f.c), cross(f.c, f.a), cross(f.a, f.b)}; }
F Shape bent(const HERE Shape &f, const HERE Shape &d) { return {cross(d.b, f.c) + cross(f.b, d.c), cross(d.c, f.a) + cross(f.c, d.a), cross(d.a, f.b) + cross(f.a, d.b)}; }
F float dot(const HERE Shape &f, const HERE Shape &g) { return dot(f.a, g.a) + dot(f.b, g.b) + dot(f.c, g.c); }
F S3 stretch(const HERE Shape &f, const HERE Shape &d) { // f'd, the half of it that is symmetric
  return {dot(f.a, d.a), (dot(f.a, d.b) + dot(f.b, d.a)) / 2, (dot(f.a, d.c) + dot(f.c, d.a)) / 2, dot(f.b, d.b), (dot(f.b, d.c) + dot(f.c, d.b)) / 2, dot(f.c, d.c)};
}
F Shape times(const HERE Shape &f, const HERE S3 &s) {
  return {f.a * s.xx + f.b * s.xy + f.c * s.xz, f.a * s.xy + f.b * s.yy + f.c * s.yz, f.a * s.xz + f.b * s.yz + f.c * s.zz};
}
F float longest(const HERE Shape &f) { // no stretch at this place is larger, but for a few in a hundred
  S3 m = stretch(f, f);
  f3 v = make_float3(1, .9f, .8f);
#pragma unroll
  for (int k = 0; k < 4; k++) v = unit(mul(m, v));
  return 1.02f * sqrtf(norm(mul(m, v)));
}
F f3 middle(int q) { return make_float3(q & 1 ? .75f : .25f, q & 2 ? .75f : .25f, q & 4 ? .75f : .25f); }
// The empty part of a cube resists being bent other than the filled one, by the hundredth part that inside.h says. All that moves the
// corners evenly costs nothing: left are four ways to bend, xy, yz, zx and xyz, and a matrix for them that never changes (cellH, see device.inc).
F float bends(int k, int way) { // how corner k goes along
  int a = k & 1, b = k >> 1 & 1, c = k >> 2;
  return (way == 0 ? a ^ b : way == 1 ? b ^ c : way == 2 ? c ^ a : a ^ b ^ c ^ 1) ? -1.f : 1.f;
}
F void hollow(int i, const HERE f3 *x, HERE f3 *y) { // what each way to bend is met with, by the corners' moves
  f3 b[4];
#pragma unroll
  for (int j = 0; j < 4; j++) {
    b[j] = zero();
#pragma unroll
    for (int k = 0; k < 8; k++) b[j] += x[k] * bends(k, j);
  }
  f4 p = g.cellH[3 * i], q = g.cellH[3 * i + 1], r = g.cellH[3 * i + 2];
  y[0] = b[0] * p.x + b[1] * p.y + b[2] * p.z + b[3] * p.w, y[1] = b[0] * p.y + b[1] * q.x + b[2] * q.y + b[3] * q.z;
  y[2] = b[0] * p.z + b[1] * q.y + b[2] * r.x + b[3] * r.y, y[3] = b[0] * p.w + b[1] * q.z + b[2] * r.y + b[3] * r.z;
}
F f3 bentBack(const HERE f3 *y, int k) { return y[0] * bends(k, 0) + y[1] * bends(k, 1) + y[2] * bends(k, 2) + y[3] * bends(k, 3); }
// Each of a team has a part of eight sums and wants one of them, its own: halves change hands, then quarters, then one.
F f3 dealt(HERE f3 *v, int sub) {
  unsigned us = 0xffu << (threadIdx.x & 24);
#pragma unroll
  for (int o = 4; o; o >>= 1)
#pragma unroll
    for (int k = 0; k < o; k++) {
      f3 keep = sub & o ? v[k + o] : v[k], give = sub & o ? v[k] : v[k + o];
      v[k] = make_float3(keep.x + __shfl_xor_sync(us, give.x, o), keep.y + __shfl_xor_sync(us, give.y, o), keep.z + __shfl_xor_sync(us, give.z, o));
    }
  return v[0];
}
// Slope and curvature of -log j, the parabola below a hundredth: `flat` of inside.h.
F float2 flat(float j) {
  float l = max(j, .01f);
  return make_float2(-1 / l + min(0.f, j - .01f) * 1e4f, 1 / (l * l));
}
// Forces and stiffness at the places of now. Then what hangs on them.
F void cubes_(int i, int sub, int) {
  if (i < g.cells) {
    const THERE int *v = g.cellV + 8 * i;
    f4 m = g.cellK[i], p = g.cellP[8 * i + sub];
    const bool part = m.w < 0;
    m.w = fabsf(m.w);
    f3 x[8];
    d3 at0 = now(v[0]);
#pragma unroll
    for (int k = 0; k < 8; k++) x[k] = thin(now(v[k]) - at0);
    Shape f = {zero(), zero(), zero()};
#pragma unroll
    for (int a = 0; a < 8; a++) grow(f, x[a], slopeAt(xyz(p), a, m.w));
    Shape co = cofactor(f);
    float all = team(p.w), j = p.w > 0 ? dot(f.a, co.a) : 1, r = m.x * m.z / g.now->h;
    float2 log_ = flat(j);
    float press = m.y * (team(p.w * (j - 1)) / all) + m.x * log_.x, steep = m.x * log_.y;
    float bound = p.w > 0 ? m.x / longest(f) : 0, soft = min(max(press, -bound), bound); // what the matrix takes, so that it stays positive
    g.cellF[8 * i + sub] = short(rintf(max(-32767.f, min(32767.f, soft / m.x * SOFT))));
    Shape s = f * m.x;
    if (m.z > 0) {
      Shape e = {zero(), zero(), zero()};
      d3 was0 = g.x0[v[0]];
#pragma unroll
      for (int a = 0; a < 8; a++) grow(e, thin(g.x0[v[a]] - was0), slopeAt(xyz(p), a, m.w));
      S3 a = stretch(f, f), b = stretch(e, e);
      s += times(f, S3{(a.xx - b.xx) * r, (a.xy - b.xy) * r, (a.xz - b.xz) * r, (a.yy - b.yy) * r, (a.yz - b.yz) * r, (a.zz - b.zz) * r});
    }
    s = (s + co * press) * p.w;
    f3 force = zero();
    if (part) { f3 y[4]; hollow(i, x, y), force = bentBack(y, sub); }
    // One corner after the other: sums for all at once would not fit into the registers.
#pragma unroll
    for (int a = 0; a < 8; a++) {
      f3 b = slopeAt(xyz(p), a, m.w), own = times(co, b), y = team(times(s, b)), swell = team(own * p.w) * sqrtf(m.y / all);
      float l = dot(b, b), q = r * p.w;
      S3 d = {0, 0, 0, 0, 0, 0};
      if (m.z > 0) add(d, f.a, l), add(d, f.b, l), add(d, f.c, l), add(d, times(f, b), 1);
      d = {d.xx * q + m.x * l * p.w, d.xy * q, d.xz * q, d.yy * q + m.x * l * p.w, d.yz * q, d.zz * q + m.x * l * p.w};
      add(d, own, steep * p.w);
      d = team(d), add(d, swell, 1);
      if (sub == a) {
        g.cellOut[8 * i + a] = y + force, g.cellG[8 * i + a] = swell;
        THERE float *o = g.cellD + 6 * (8 * i + a);
        o[0] = d.xx, o[1] = d.xy, o[2] = d.xz, o[3] = d.yy, o[4] = d.yz, o[5] = d.zz;
      }
    }
  } else if ((i -= g.cells) < g.hangs) {
    int4 v = g.hangV[i]; f4 u = g.hangAt[i], w = g.hangW[i];
    const THERE int *c = g.cellV + 8 * v.w;
    d3 o = now(c[0]);
    f3 z = thin(now(c[sub]) - o) * -shareAt(xyz(u), sub);
    if (sub < 3) z += thin(now(at(v, sub)) - o) * at(w, sub);
    z = team(z);
    if (!sub) g.hangOut[i] = z * u.w;
  }
}
TEAMED(cubes, (int), (i, sub, 0))
// The matrix of all that times the next direction.
// The eight corners' moves to the change of shape at u, and back from a stress there to the corners.
F Shape bending(const HERE f3 *x, f3 u, float s) {
  const float y = 1 - u.y, z = 1 - u.z;
  f3 a = x[1] - x[0], b = x[3] - x[2], c = x[5] - x[4], d = x[7] - x[6]; // along x at the four edges, and the places on those
  f3 e = x[0] + a * u.x, f = x[2] + b * u.x, h = x[4] + c * u.x, k = x[6] + d * u.x;
  return {((a * y + b * u.y) * z + (c * y + d * u.y) * u.z) * s, ((f - e) * z + (k - h) * u.z) * s, ((h - e) * y + (k - f) * u.y) * s};
}
F void pushed(HERE f3 *f, const HERE Shape &t, f3 u, float s) {
  const float y = 1 - u.y, z = 1 - u.z, x = 1 - u.x;
  f3 a = t.a * s, b = t.b * s, c = t.c * s;
  f3 p = a * (y * z), q = b * -z - c * y;
  f[0] += q * x - p, f[1] += q * u.x + p;
  p = a * (u.y * z), q = b * z - c * u.y;
  f[2] += q * x - p, f[3] += q * u.x + p;
  p = a * (y * u.z), q = c * y - b * u.z;
  f[4] += q * x - p, f[5] += q * u.x + p;
  p = a * (u.y * u.z), q = b * u.z + c * u.y;
  f[6] += q * x - p, f[7] += q * u.x + p;
}
// Of a place only what is laborious to work out again was kept, the change of shape comes from where the corners are, which cubes share.
// What the volume adds is how it grows with each corner, times what all corners make of it (cellG, times the root of how firm it is). wide: so many threads to a cube, 1 or 8. Few cubes are done sooner by eight, many by one, which has no sums to hand on.
F void volume(int i, const HERE f3 *x, HERE f3 *y) {
  float more = 0;
#pragma unroll
  for (int k = 0; k < 8; k++) y[k] = g.cellG[8 * i + k], more += dot(y[k], x[k]);
#pragma unroll
  for (int k = 0; k < 8; k++) y[k] = y[k] * more;
}
F void inner_(int i, int sub, int wide) {
  if (i >= g.cells) return;
  int v[8]; f3 x[8], at_[8], y[8];
#pragma unroll
  for (int k = 0; k < 8; k++) v[k] = g.cellV[8 * i + k];
#pragma unroll
  for (int k = 0; k < 8; k++) x[k] = xyz(g.toward[v[k]]), at_[k] = xyz(g.near[v[k]]), y[k] = zero();
  const int4 kept = *(const THERE int4 *)(g.cellF + 8 * i);
  f4 m = g.cellK[i];
  const bool part = m.w < 0;
  m.w = fabsf(m.w);
  const float full = 1 / (8 * m.w * m.w * m.w);
  if (wide == 1) volume(i, x, y);
#pragma nounroll
  for (int q = sub; q < 8; q += wide) {
    f4 p = part ? g.cellP[8 * i + q] : four(middle(q), full);
    const int two = q < 4 ? (q < 2 ? kept.x : kept.y) : (q < 6 ? kept.z : kept.w);
    Shape f = bending(at_, xyz(p), m.w), co = cofactor(f), d = bending(x, xyz(p), m.w);
    float own = dot(co, d), steep = m.x * flat(p.w > 0 ? dot(f.a, co.a) : 1).y;
    Shape s = d * m.x + bent(f, d) * ((q & 1 ? high(two) : low(two)) * (m.x / SOFT)) + co * (steep * own);
    if (m.z > 0) s += times(f, stretch(f, d)) * (2 * m.x * m.z / g.now->h);
    pushed(y, s * p.w, xyz(p), m.w);
  }
  if (wide > 1) {
    f3 z = dealt(y, sub);
    float more = 0;
#pragma unroll
    for (int k = 0; k < 8; k++) y[k] = g.cellG[8 * i + k], more += dot(y[k], x[k]);
#pragma unroll
    for (int k = 0; k < 8; k++) if (sub == k) z += y[k] * more;
    if (part) hollow(i, x, y), z += bentBack(y, sub);
    g.cellOut[8 * i + sub] = z;
  } else {
    f3 z[4];
    if (part) hollow(i, x, z);
#pragma unroll
    for (int k = 0; k < 8; k++) { if (part) y[k] += bentBack(z, k); g.cellOut[8 * i + k] = y[k]; }
  }
}
F void hung_(int i, int) { // the springs
  if (i >= g.hangs) return;
  int4 v = g.hangV[i]; f4 u = g.hangAt[i], w = g.hangW[i];
  int c[8]; f3 x[8], z = zero();
#pragma unroll
  for (int k = 0; k < 8; k++) c[k] = g.cellV[8 * v.w + k];
#pragma unroll
  for (int k = 0; k < 8; k++) x[k] = xyz(g.toward[c[k]]);
#pragma unroll
  for (int k = 0; k < 3; k++) z += xyz(g.toward[at(v, k)]) * at(w, k);
#pragma unroll
  for (int k = 0; k < 8; k++) z += x[k] * -shareAt(xyz(u), k);
  g.hangOut[i] = z * u.w;
}
// What a point gets of it.
F f3 gathered(int i, int sub, int wide) {
  f3 s = zero();
  for (int k = g.cellFrom[i] + sub, end = g.cellFrom[i + 1]; k < end; k += wide) s += g.cellOut[g.cellAt[k]];
  for (int k = g.hangFrom[i] + sub, end = g.hangFrom[i + 1]; k < end; k += wide) { Part q = load(g.hangIn + k); s += g.hangOut[q.t] * q.w; }
  return s;
}
// The same for one thread alone: eight at a time, or each load would wait for the one before it.
F f3 gathered(int i) {
  f3 s = zero();
  for (int k = g.cellFrom[i], end = g.cellFrom[i + 1]; k < end; k += 8) {
    int at[8]; f3 v[8];
#pragma unroll
    for (int j = 0; j < 8; j++) at[j] = g.cellAt[min(k + j, end - 1)];
#pragma unroll
    for (int j = 0; j < 8; j++) v[j] = g.cellOut[at[j]];
#pragma unroll
    for (int j = 0; j < 8; j++) s += v[j] * (k + j < end ? 1.f : 0.f);
  }
  for (int k = g.hangFrom[i], end = g.hangFrom[i + 1]; k < end; k += 8) {
    Part q[8]; f3 v[8];
#pragma unroll
    for (int j = 0; j < 8; j++) q[j] = load(g.hangIn + min(k + j, end - 1));
#pragma unroll
    for (int j = 0; j < 8; j++) v[j] = g.hangOut[q[j].t];
#pragma unroll
    for (int j = 0; j < 8; j++) s += v[j] * (k + j < end ? q[j].w : 0.f);
  }
  return s;
}
// The forces here, and what the point itself has to do with them. There is no matrix: whoever needs it asks the triangles.
F void forces_(int i, int sub, int) {
  if (i >= g.worn) return;
  float mass = g.held[i] ? 0 : g.mass[i] * g.now->inert * airOf(i), stiff = g.bent[i] + mass;
  f3 s = (xyz(g.d[i]) - g.yr[i]) * mass, me = xyz(g.near[i]);
  if (g.thrusts) s -= g.thrust[i];
  if (g.bags && !sub) s -= swelling(i);
  S3 m = {stiff, 0, 0, stiff, 0, stiff};
  if (g.breezes) {
    f3 p = g.breeze0[i], q = g.breeze1[i];
    S3 wind = {p.x, p.y, p.z, q.x, q.y, q.z};
    m.xx += p.x, m.xy += p.y, m.xz += p.z, m.yy += q.x, m.yz += q.y, m.zz += q.z;
    s += mul(wind, xyz(g.d[i]) - make_float3(g.gust[0], g.gust[1], g.gust[2]) * g.now->h);
  }
  if (sub) s = zero(), m = {0, 0, 0, 0, 0, 0};
  if (g.cells) s += gathered(i, sub, TEAM);
  for (int k = g.cs[i] + sub, end = g.cs[i + 1]; k < end; k += TEAM) {
    int code = g.cc[k], n = code >> 7;
    f4 b = g.bb[n];
    s += xyz(g.tf[2 * n]) * corner(b, code & 3, false) + xyz(g.tf[2 * n + 1]) * corner(b, code & 3, true);
    Weave t = weave(code);
    float ww = t.w * t.w, ff = t.f * t.f, wf = t.w * t.f, same = t.s0 * ww + t.s1 * ff + 2 * t.turn * wf;
    add(m, t.U, t.cu * ww + t.shear * (ff - wf)), add(m, t.V, t.cv * ff + t.shear * (ww - wf)), add(m, t.U + t.V, t.shear * wf), add(m, same);
  }
  for (int k = g.bs[i] + 8 * sub, end = g.bs[i + 1]; k < end; k += 8 * TEAM) {
    Part r[8]; f4 x[8];
#pragma unroll
    for (int z = 0; z < 8; z++) r[z] = load(g.far + k + z);
#pragma unroll
    for (int z = 0; z < 8; z++) x[z] = g.near[r[z].t];
#pragma unroll
    for (int z = 0; z < 8; z++) s += (xyz(x[z]) - me) * r[z].w;
  }
  for (int k = g.gs[i] + sub, end = g.gs[i + 1]; k < end; k += TEAM) {
    f4 r = g.gc[k]; int code = __float_as_int(r.w), n = code / 4, a = code % 4;
    f4 e1 = g.vturn[3 * n], e2 = g.vturn[3 * n + 1], nn = g.vturn[3 * n + 2];
    s -= xyz(e1) * r.x + xyz(e2) * r.y + xyz(nn) * r.z;
    if (a < 3) {
      f3 g1 = xyz(nn) * e1.w + xyz(e2) * e2.w, g2 = xyz(nn) * nn.w;
      s += a == 0 ? g1 + g2 : a == 1 ? -g1 : -g2;
    }
  }
  if (g.cells && !sub) add(m, g.hung[i]);
  s = team(s), m = team(m);
  if (!sub) g.plain[i] = s, g.ad[i] = make_float4(0, 0, 0, 0), g.heft[i] = mass, g.ownA[i] = make_float4(m.xx, m.xy, m.xz, m.yy), g.ownB[i] = make_float2(m.yz, m.zz);
}
TEAMED(forces, (int), (i, sub, 0))
F void forcesCorner_(int i, int) {
  if ((i += g.worn) >= g.c) return;
  float mass = g.mass[i] * g.now->inert * airOf(i);
  S3 m = {0, 0, 0, 0, 0, 0};
  add(m, mass + g.hung[i]);
  for (int q = g.cellFrom[i]; q < g.cellFrom[i + 1]; q++) {
    const THERE float *a = g.cellD + 6 * g.cellAt[q];
    m.xx += a[0], m.xy += a[1], m.xz += a[2], m.yy += a[3], m.yz += a[4], m.zz += a[5];
  }
  g.res[i] = four((g.yr[i] - xyz(g.d[i])) * mass - gathered(i), 0), g.heft[i] = mass, g.ownA[i] = make_float4(m.xx, m.xy, m.xz, m.yy), g.ownB[i] = make_float2(m.yz, m.zz);
}
KERNEL(forcesCorner, (int), (i, 0))

// ---- iterations. Items are the points and after them the touches.
F void meetings_(int i, int touches) { // the touches' moves so far
  if (i >= touches) return;
  int4 v = g.tv[i]; f4 w = g.tw[i];
  f3 z = zero();
  for (int j = 0; j < 4; j++) z += xyz(g.d[at(v, j)]) * at(w, j);
  g.tz[i] = four(z, 0);
}
KERNEL(meetings, (int touches), (i, touches))
// The next direction, the matrix times it and what that is worth, and the slope of what is one-sided
// at eight places along it, less that here. Eleven sums.
#define SUMS 11
F float turning(int first, const HERE float *now, const HERE float *last) { return !(first & 1) && ASK(last[0]) > 0 ? max(0.f, (now[0] - now[1]) / last[0]) : 0; }
F float reach_(int first, float scale) { return (first == 1 ? 1.f : scale) / 16; } // 1: nothing is known yet, 3: only the direction starts anew
F void turn_(int i, float beta) { // it is read a hundred times and more: once and for all here
  if (i >= g.n) return;
  if (g.held[i] && i >= g.c) return; // most of a body: nothing to do, and nothing to carry
  f4 y = g.alone[i];
  f3 p = beta > 0 ? (xyz(y) + xyz(g.toward[i]) * beta) * y.w : xyz(y) * y.w;
  g.toward[i] = four(p, 0);
  if (g.bags && i < g.worn) pour(&g.lean[g.bagAt[i]], dot(xyz(g.swell[i]), p));
}
F float acrossFlesh(int i, int sub, f3 p, float u, HERE float *a) {
  f3 z, d = xyz(g.d[i]); float k, along;
  float f0 = dot(p, flesh(i, d, k, along, z)), q = dot(z, p), l;
  if (!sub) a[1] += k * dot(p, p) + along * q * q;
  return dot(p, flesh(i, d + p * u, k, l, z)) - f0;
}
// Of a team each has one of the eight places: `line`. An array it could pick its place in would lie in memory.
F void acrossPoint(int i, int sub, float t, HERE float *a, HERE float &line) {
  if (i < g.n) {
    f3 p = xyz(g.toward[i]);
    float u = t * float(1 << sub);
    if (!sub) a[2] += dot(p, xyz(g.res[i]));
    if (i < g.c) {
      f3 q = zero(), y = zero();
      float2 e = make_float2(0, 0);
      // By how much the others move otherwise: rounded numbers then don't hold a cloth that moves as a whole.
      for (int k = g.cs[i] + sub, end = g.cs[i + 1]; k < end; k += TEAM) {
        Weave t = weave(g.cc[k]);
        f4 n = g.toward[t.next], l = g.toward[t.last];
        f3 b = xyz(n) - p, c = xyz(l) - p, du = b * t.wn + c * t.wl, dv = b * t.fn + c * t.fl;
        float x = dot(t.U, du), y = dot(t.V, dv), z = (dot(t.V, du) + dot(t.U, dv)) * t.shear;
        q += (t.U * (t.cu * x) + t.V * z + du * t.s0 + dv * t.turn) * t.w + (t.V * (t.cv * y) + t.U * z + dv * t.s1 + du * t.turn) * t.f;
        e.x += t.lu * x, e.y += t.lv * y;
      }
      if (g.exact) {
        for (int k = g.bs[i] + 8 * sub, end = g.bs[i + 1]; k < end; k += 8 * TEAM) {
          Part r[8]; f4 o[8];
#pragma unroll
          for (int z = 0; z < 8; z++) r[z] = load(g.far + k + z);
#pragma unroll
          for (int z = 0; z < 8; z++) o[z] = g.toward[r[z].t];
#pragma unroll
          for (int z = 0; z < 8; z++) y += (xyz(o[z]) - p) * r[z].w;
        }
        q += y, y = zero();
      } else for (int k = g.bs[i] + 8 * sub, end = g.bs[i + 1]; k < end; k += 8 * TEAM) {
        int4 r[2] = {*(const THERE int4 *)(g.thin + k), *(const THERE int4 *)(g.thin + k + 4)};
        const int b[8] = {r[0].x, r[0].y, r[0].z, r[0].w, r[1].x, r[1].y, r[1].z, r[1].w}; f4 o[8];
#pragma unroll
        for (int z = 0; z < 8; z++) o[z] = g.toward[i + (b[z] >> 11)];
#pragma unroll
        for (int z = 0; z < 8; z++) y += (xyz(o[z]) - p) * float(b[z] << 21 >> 21);
      }
      q += y * g.unit[i];
      if (g.cells) q += gathered(i, sub, TEAM);
      q = team(q), e.x = team(e.x), e.y = team(e.y);
      q += p * g.heft[i];
      if (g.breezes) {
        f3 u = g.breeze0[i], v = g.breeze1[i];
        S3 wind = {u.x, u.y, u.z, v.x, v.y, v.z};
        q += mul(wind, p);
      }
      if (g.bags) { // all of a bag feels it when one point makes it smaller
        q += xyz(g.swell[i]) * (g.swell[i].w * float(poured(&g.lean[g.bagAt[i]])));
      }
      if (!sub) g.ap[i] = four(q, 0), g.eStep[i] = e;
      float2 r = g.rise[i], at0 = g.eNow[i], m = g.more[i], pull = g.pull[i];
      float f, k; Law l = lawOf(i);
      if (!sub) a[0] += dot(p, q), a[1] += r.x * e.x * e.x + r.y * e.y * e.y;
      if (slack(i)) line += acrossFlesh(i, sub, p, u, a);
      u /= g.pArea[i];
      tense(l, 0, at0.x + u * e.x, f, k), line += e.x * ((f - pull.x) / 3 - m.x);
      tense(l, 1, at0.y + u * e.y, f, k), line += e.y * ((f - pull.y) / 3 - m.y);
    } else if (!g.held[i] && dot(p, p) > 0) {
      line += acrossFlesh(i, sub, p, u, a);
    }
  }
}
F void acrossTouch(int i, float t, HERE float *a) {
  int4 v = g.tv[i]; f4 w = g.tw[i];
  Touch c = touch(i);
  f3 z = xyz(g.tz[i]), u;
    f4 o[4] = {g.toward[v.x], g.toward[v.y], g.toward[v.z], g.toward[v.w]};
  f3 dz = xyz(o[0]) * w.x;
  dz += xyz(o[1]) * w.y, dz += xyz(o[2]) * w.z, dz += xyz(o[3]) * w.w;
  g.tdz[i] = four(dz, 0);
  float kn, acr, along, f0 = dot(dz, tug(c, z, kn, acr, along, u, true));
  float x = dot(c.n, dz), q = dot(c.m, dz), r = dot(u, dz), k, y, l;
  a[1] += kn * x * x + acr * (dot(dz, dz) - q * q) + along * r * r;
#pragma unroll
  for (int j = 0; j < 8; j++) a[3 + j] += dot(dz, tug(c, z + dz * (t * float(1 << j)), k, y, l, u, false)) - f0;
}
F void across_(int i, int sub, int touches, float t, HERE float *a, HERE float &line) {
  if (i < g.n) acrossPoint(i, sub, t, a, line);
  else if (i - g.n < touches) acrossTouch(i - g.n, t, a);
}
F float way(const HERE float *q, float u) { // where the slope is gone
  float a = q[0], down = q[2];
  float at0 = 0, s0 = -down, t = 0;
  bool done = !(down > 0);
  for (int j = 0; j < 8; j++, u *= 2) {
    float s1 = q[3 + j] + a * u - down;
    if (!done && s1 >= -.02f * down) t = s1 <= 0 ? u : at0 + (u - at0) * s0 / (s0 - s1), done = true;
    if (!done) at0 = u, s0 = s1;
  }
  return done ? t : at0;
}
F float scaled(float t) { return ASK(t) > 0 ? min(4.f, max(.05f, t)) : 1; }
F void go_(int i, int touches, float t, int move) {
  if (i < g.n) {
    if (move && !(g.held[i] && i >= g.c)) {
      f3 p = xyz(g.toward[i]);
      g.d[i] = four(xyz(g.d[i]) + p * t, 0);
      if (i < g.c) g.ad[i] = four(xyz(g.ad[i]) + xyz(g.ap[i]) * t, 0);
    }
    if (i < g.c) {
      float2 e = g.eNow[i], pull = g.pull[i], f, k;
      float area = g.pArea[i], q = 1 / (3 * area); Law l = lawOf(i);
      if (move) e.x += g.eStep[i].x * t / area, e.y += g.eStep[i].y * t / area, g.eNow[i] = e;
      tense(l, 0, e.x, f.x, k.x), tense(l, 1, e.y, f.y, k.y);
      g.more[i] = make_float2((f.x - pull.x) / 3, (f.y - pull.y) / 3), g.rise[i] = make_float2(k.x * q, k.y * q);
    }
  } else if ((i -= g.n) < touches) {
    f3 z = xyz(g.tz[i]), u; float k, a, b;
    Touch c = touch(i);
    if (move && c.layer < 0)
      z += xyz(g.tdz[i]) * t, g.tz[i] = four(z, 0);
    else if (move) {
      // Who would run through most of its gap in one go is held back alone; else one point that jams would stop them all.
      f3 dz = xyz(g.tdz[i]);
      z += dz * t, g.tz[i] = four(z, 0);
      float gap = c.u0 * c.layer + dot(c.n, z), x = -dot(c.n, dz), far = g.fraction * max(gap, c.low * c.layer);
      if (ASK(x) > far) {
        int4 v = g.tv[i]; f4 w = g.tw[i];
        for (int j = 0; j < 4; j++) if (at(w, j) != 0 && at(v, j) < g.c) atomicMin(&g.lim[at(v, j)], __float_as_uint(far / x));
      }
    }
    f3 f = tug(c, z, k, a, b, u, true);
    g.tforce[i] = four(f, c.layer < 0 ? 0 : norm(f)); // how hard contacts press, for rest_
    S3 m = {0, 0, 0, 0, 0, 0};
    if (c.layer < 0) add(m, a), add(m, u, b);
    else add(m, c.n, k), add(m, a), add(m, c.m, -a); // friction as to where it sticks: with the true slope it would slide on for ever
    g.tk0[i] = make_float4(m.xx, m.xy, m.xz, m.yy), g.tk1[i] = make_float4(m.yz, m.zz, 0, 0);
  }
}
F f3 over(f3 s, const HERE S3 &m) { // m^-1 s
  float d0 = m.xx, l1 = m.xy / d0, l2 = m.xz / d0, d1 = m.yy - l1 * m.xy, c = m.yz - l2 * m.xy, l3 = c / d1, d2 = m.zz - l2 * m.xz - l3 * c;
  if (!(d0 > 0 && d1 > 1e-6f * m.yy && d2 > 1e-6f * m.zz)) return s * (3 / (m.xx + m.yy + m.zz));
  float p = s.x, q = s.y - l1 * p, r = (s.z - l2 * p - l3 * q) / d2, y = q / d1 - l3 * r;
  return make_float3(p / d0 - l1 * y - l2 * r, y, r);
}
// Would it go further by itself than the next step can make up for? And that is more than rounding. A corner of a cube with little
// in it is held by less than its weight here says: .1 mm, then.
F bool late(int i, f3 s, const HERE S3 &own, float held) {
  return dot(s, over(s, own)) > g.carry * g.carry * min(g.rated[i] * g.now->inert * airOf(i), (own.xx + own.yy + own.zz) / 3) && norm(s) > g.losing * held;
}
// What is left, and what each point alone would do about it with the stiffness it has just now: a contact
// that closes in between is a hundred thousand times as stiff as the cloth was before.
F void rest_(int i, int sub, int touches, HERE float *a) {
  if (i < g.n && !g.held[i]) {
    f3 s; S3 m = {0, 0, 0, 0, 0, 0}; float held = 0; // how hard contacts press on it from all sides
    if (i < g.c) {
      s = zero();
      if (!sub) {
        f4 b = g.ownA[i]; float2 z = g.ownB[i];
        m = {b.x, b.y, b.z, b.w, z.x, z.y};
        s = g.plain[i] + xyz(g.ad[i]);
      }
      // The triangles lie in their order around the point, so that of two that follow each other both know what moves the
      // threads at the point between them.
      f3 allU = zero(), allV = zero();
      for (int k = g.cs[i], end = g.cs[i + 1]; k < end; k += TEAM) {
        bool here = k + sub < end;
        int code = here ? g.cc[k + sub] : 0;
        f3 u = zero(), v = zero();
        float2 r[2] = {make_float2(0, 0), make_float2(0, 0)};
        if (here) {
          Weave t = weave(code);
          float2 a = g.more[i], b = g.more[t.next], c = g.more[t.last];
          r[0] = g.rise[t.next], r[1] = g.rise[t.last];
          u = t.U * (t.lu * t.w), v = t.V * (t.lv * t.f);
          s += u * (a.x + b.x + c.x) + v * (a.y + b.y + c.y), allU += u, allV += v;
          if (code & 4) add(m, u, r[0].x), add(m, v, r[0].y);
        }
        f3 x = lane(u, code >> 4 & 7), y = lane(v, code >> 4 & 7);
        if (here && code & 8) u += x, v += y;
        if (here) add(m, u, r[1].x), add(m, v, r[1].y);
      }
      allU = team(allU), allV = team(allV);
      if (!sub) add(m, allU, g.rise[i].x), add(m, allV, g.rise[i].y);
      if (!sub && slack(i)) { f3 u; float k, l; s += flesh(i, xyz(g.d[i]), k, l, u), add(m, k); }
    } else {
      f3 u; float k, l;
      s = flesh(i, xyz(g.d[i]), k, l, u);
      if (sub) s = zero(); else add(m, k);
    }
    S3 own = m; // without contacts
    for (int e = g.from[i] + 8 * sub, end = g.from[i + 1]; e < end; e += 8 * TEAM) {
      Part q[8]; f4 f[8], x[8], y[8];
#pragma unroll
      for (int k = 0; k < 8; k++) q[k] = load(g.in + min(e + k, end - 1));
#pragma unroll
      for (int k = 0; k < 8; k++) f[k] = g.tforce[q[k].t], x[k] = g.tk0[q[k].t], y[k] = g.tk1[q[k].t];
#pragma unroll
      for (int k = 0; k < 8; k++) {
        float w = e + k < end ? q[k].w : 0, z = w * w;
        s += xyz(f[k]) * w, held += f[k].w * fabsf(w);
        m.xx += x[k].x * z, m.xy += x[k].y * z, m.xz += x[k].z * z, m.yy += x[k].w * z, m.yz += y[k].x * z, m.zz += y[k].y * z;
      }
    }
    s = -team(s), m = team(m), held = team(held);
    if (i < g.c && g.from[i + 1] > g.from[i]) own = team(own); else own = m;
    if (sub) return;
    f3 y = over(s, m);
    if (g.hangs) { // up_ does the sums
      g.ago[i] = four(xyz(g.res[i]), 0); // the last number: whether it is late
      if (i < g.c) {
        S3 b = m;
        if (g.upFrom[i] < g.upFrom[i + 1]) { // skin: how much of a move of its cube it goes along with, against what touches it
          float k = g.hung[i];
          b = {1, 0, 0, 1, 0, 1};
          if (g.from[i] < g.from[i + 1]) {
            f3 x = over(make_float3(k, 0, 0), m), y = over(make_float3(0, k, 0), m), z = over(make_float3(0, 0, k), m);
            b = {x.x, x.y, x.z, y.y, y.z, z.z};
          }
        }
        g.block0[i] = make_float3(b.xx, b.xy, b.xz), g.block1[i] = make_float3(b.yy, b.yz, b.zz);
      }
    } else
      a[0] += ASK(dot(s, y)), a[1] += dot(xyz(g.res[i]), y);
    // What contacts hold is asked as if they let go. The skin of a solid has no weight that could be lost, there it is only out
    // of place, and by how much contacts decide.
    if (i < g.c && late(i, s, g.mass[i] > 0 ? own : m, held)) { if (g.hangs) g.ago[i].w = 1; else a[2]++; }
    float tame = g.tame[i], lim = __uint_as_float(g.lim[i]);
    tame = lim < 1 ? max(1e-3f, tame * lim) : min(1.f, 2 * tame);
    if (g.hangs && i < g.worn && g.upFrom[i] < g.upFrom[i + 1]) tame = 1; // skin of solids moves together with what it touches: held back alone it would be torn from it
    g.tame[i] = tame, g.lim[i] = __float_as_uint(1.f);
    g.res[i] = four(s, held), g.alone[i] = four(y, tame);
  } else if (i < g.c && !sub) {
    g.res[i] = g.alone[i] = make_float4(0, 0, 0, 0);
    if (g.hangs) g.ago[i] = g.res[i];
  }
}
// The skin of a solid hangs on its cubes by springs ten times as firm as they are. Each point by itself, skin would
// wait for the cubes and they for it. So a corner answers for the skin on it too (downCorner_), and the skin goes along (up_),
// as far as what touches it lets go: that is the skin solved for, exactly but for what its points do to each other.
//
// Where skins of two solids touch, neither stands still for the other: moving both together costs only what they hang by, but
// each point by itself reckons with the contact, which is up to a thousand times firmer, and rounds grew with every piece in a stack. So all skin that touches something is solved for together, with its contacts and
// without the cubes: a fixed polynomial of each point's own answer (Chebyshev's, Golub and Varga 1961), which stays symmetric and sums nothing
// across the card. It is meant for all that is stiffer than EASE_LEAST of the stiffest.
F bool eases(int i) { return g.upFrom[i] < g.upFrom[i + 1] && !g.held[i] && g.from[i] < g.from[i + 1]; }
F f3 byItself(int i, f3 v) { f3 p = g.block0[i], q = g.block1[i]; return mul(S3{p.x, p.y, p.z, q.x, q.y, q.z}, v) * (1 / g.hung[i]); }
F void easeStart_(int i, int sub, int up) { // up: what is asked for is not what is left, but to go along with the cubes
  if (i >= g.worn) return;
  if (!eases(i)) { if (!sub) g.easeD[i] = make_float4(0, 0, 0, 0); return; }
  f3 v = zero();
  if (up) {
    for (int e = g.upFrom[i] + sub, end = g.upFrom[i + 1]; e < end; e += TEAM) { Part t = load(g.wearer + e); v += xyz(g.alone[t.t]) * t.w; }
    v = team(v) * g.hung[i];
  } else v = xyz(g.res[i]);
  if (!sub) g.easeR[i] = four(v, 0), g.easeX[i] = make_float4(0, 0, 0, 0), g.easeD[i] = four(byItself(i, v) * (1 / EASE_MID), 0);
}
F void easePull_(int i, int touches) {
  if (i >= touches) return;
  int4 v = g.tv[i]; f4 w = g.tw[i], a = g.tk0[i], b = g.tk1[i];
  f3 z = zero();
  for (int j = 0; j < 4; j++) if (at(v, j) < g.worn) z += xyz(g.easeD[at(v, j)]) * at(w, j);
  g.easeF[i] = four(mul(S3{a.x, a.y, a.z, a.w, b.x, b.y}, z), 0);
}
F void easeMove_(int i, int sub, float again, float more) {
  if (i >= g.worn || !eases(i)) return;
  f3 s = zero();
  for (int e = g.from[i] + sub, end = g.from[i + 1]; e < end; e += TEAM) { Part q = load(g.in + e); s += xyz(g.easeF[q.t]) * q.w; }
  s = team(s);
  if (sub) return;
  f3 d = xyz(g.easeD[i]), r = xyz(g.easeR[i]) - s - d * g.hung[i];
  g.easeX[i] = four(xyz(g.easeX[i]) + d, 0), g.easeR[i] = four(r, 0), g.easeD[i] = four(d * again + byItself(i, r) * more, 0);
}
F void easeEnd_(int i, int up) {
  if (i >= g.worn || !eases(i)) return;
  f3 x = xyz(g.easeX[i]) + xyz(g.easeD[i]);
  if (up) x += xyz(g.alone[i]);
  g.alone[i] = four(x, g.alone[i].w);
}
// Corners of cubes. Nothing touches them, no thread and no bend pulls at them and nobody holds them, so there is nothing to share
// among a team and one thread does one. In a pile they are three of four points.
F void acrossCorner_(int i, HERE float *a) {
  if ((i += g.worn) >= g.c) return;
  f3 p = xyz(g.toward[i]), q = gathered(i) + p * g.heft[i];
  g.ap[i] = four(q, 0), a[0] += dot(p, q), a[2] += dot(p, xyz(g.res[i]));
}
// go_, rest_ and down in one: what is left of a corner changes by nothing but the step.
F void downCorner_(int i, float t, int both, HERE float *a) {
  if ((i += g.worn) >= g.c) return;
  f3 r = xyz(g.res[i]), ago = r;
  if (t != 0) r += xyz(g.ap[i]) * -t, g.res[i] = four(r, 0), g.d[i] = four(xyz(g.d[i]) + xyz(g.toward[i]) * t, 0);
  f3 s = r;
  f4 b = g.ownA[i]; float2 z = g.ownB[i];
  S3 own = {b.x, b.y, b.z, b.w, z.x, z.y}, m = own;
  add(m, g.dressed[i]);
  for (int e = g.downFrom[i], end = g.downFrom[i + 1]; e < end; e++) {
    Part t = load(g.wearing + e);
    if (g.held[t.t]) continue;
    f3 p = g.block0[t.t], q = g.block1[t.t]; float k = g.hung[t.t] * t.w * t.w;
    s += both && g.from[t.t] < g.from[t.t + 1] ? xyz(g.alone[t.t]) * (g.hung[t.t] * t.w) : mul(S3{p.x, p.y, p.z, q.x, q.y, q.z}, xyz(g.res[t.t])) * t.w;
    m.xx += (1 - p.x) * k, m.xy -= p.y * k, m.xz -= p.z * k, m.yy += (1 - q.x) * k, m.yz -= q.y * k, m.zz += (1 - q.z) * k;
  }
  f3 y = over(s, m);
  g.alone[i] = four(y, 1);
  a[0] += ASK(dot(r, y)), a[1] += dot(ago, y);
  if (late(i, r, own, 0)) a[2]++;
}
F void up_(int i, int sub, int both, HERE float *a) {
  if (i >= g.n) return;
  f3 y = zero(), own = xyz(g.alone[i]);
  if (i < g.c && g.upFrom[i] < g.upFrom[i + 1] && !g.held[i] && !(both && g.from[i] < g.from[i + 1])) {
    for (int e = g.upFrom[i] + sub, end = g.upFrom[i + 1]; e < end; e += TEAM) {
      Part t = load(g.wearer + e);
      y += xyz(g.alone[t.t]) * t.w;
    }
    y = team(y);
    if (sub) return;
    f3 p = g.block0[i], q = g.block1[i];
    own += mul(S3{p.x, p.y, p.z, q.x, q.y, q.z}, y), g.alone[i] = four(own, g.alone[i].w);
  }
  y = own;
  if (!sub) a[0] += ASK(dot(xyz(g.res[i]), y)), a[1] += dot(xyz(g.ago[i]), y), a[2] += g.ago[i].w;
}

// ---- winding numbers of the body
F bool shut(f3 p, f3 z) { // no side of the body here is a place for cloth
  float l = norm(z);
  if (!(l > 0)) return false;
  for (int side = 0; side < 2; side++) {
    f3 o = p + z * ((side ? -g.off : g.off) / l);
    float w = 0;
    for (int k = 0; k < g.wnodes;) {
      f4 m = g.wmid[k];
      f3 r = xyz(m) - o;
      float s = norm(r);
      if (s > 3 * m.w) w += dot(g.warea[k], r) / (s * s * s), k = g.wnode[k].x;
      else {
        int q = g.wnode[k].y;
        if (q >= 0) {
          f3 a = g.wtri[3 * q] - o, b = g.wtri[3 * q + 1] - o, c = g.wtri[3 * q + 2] - o;
          float x = norm(a), y = norm(b), h = norm(c);
          w += 2 * atan2f(dot(a, cross(b, c)), x * y * h + dot(a, b) * h + dot(b, c) * x + dot(c, a) * y);
        }
        k++;
      }
    }
    int turn = int(floorf(w / (4 * 3.14159265f) + .5f));
    for (int k = 0; k < g.homesCount; k++) if (g.homes[k] == turn) return false;
  }
  return true;
}
F void inside_(int i, int items) {
  if (i < items) g.qs[i] = shut(g.qa[i], g.qz[i]);
}
KERNEL(inside, (int items), (i, items))
F void crease_(int i, int items) { // how far from a to b it stays as it is at a
  if (i >= items) return;
  float lo = 0, hi = 1;
  f3 a = g.qa[i], b = g.qb[i] - a, z = g.qz[i];
  bool s = g.qs[i];
  for (int k = 0; k < 16; k++) {
    float m = (lo + hi) / 2;
    if (shut(a + b * m, z) == s) lo = m; else hi = m;
  }
  g.qr[i] = lo;
}
KERNEL(crease, (int items), (i, items))


#ifndef __METAL_VERSION__
// ---- a small scene: one crew of threads, all over the device, goes through the stages of the frame and meets
// after each. Nothing waits for a launch; a launch costs ten times as much here as such a meeting.
F void meet() {
  __syncthreads();
  if (threadIdx.x == 0) {
    __threadfence();
    int mine = *(volatile int *)&g.meeting[1];
    if (atomicAdd(&g.meeting[0], 1) == gridDim.x - 1) g.meeting[0] = 0, __threadfence(), *(volatile int *)&g.meeting[1] = mine + 1;
    else for (long long since = clock64(); *(volatile int *)&g.meeting[1] == mine;)
      if (clock64() - since > 10000000000ll) __trap(); // seconds: somebody is gone. An error is better than a wait without end
    __threadfence();
  }
  __syncthreads();
}
F int upTo(int *sh, int s) { // the sum of s over the threads of the block before this one; sh[255] is all of them
  sh[threadIdx.x] = s, __syncthreads();
  for (int o = 1; o < 256; o *= 2) {
    int t = threadIdx.x >= o ? sh[threadIdx.x - o] : 0;
    __syncthreads(), sh[threadIdx.x] += t, __syncthreads();
  }
  return threadIdx.x ? sh[threadIdx.x - 1] : 0;
}
F void starts(int *sh) { // where the touches of each point begin: each thread its stretch of the points
  int me = blockIdx.x * 256 + threadIdx.x, each = (g.n + gridDim.x * 256 - 1) / (gridDim.x * 256), a = min(me * each, g.n), b = min(a + each, g.n), s = 0, *all = (int *)g.partA;
  for (int i = a; i < b; i++) s += g.cnt[i];
  int before = upTo(sh, s);
  if (threadIdx.x == 0) all[blockIdx.x] = sh[255];
  meet();
  s = 0;
  for (int k = threadIdx.x; k < gridDim.x; k += 256) if (k < blockIdx.x) s += all[k];
  upTo(sh, s), s = sh[255] + before;
  for (int i = a; i < b; i++) { int m = g.cnt[i]; g.from[i] = g.cnt[i] = s, s += m; }
  if (a < b && b == g.n) g.from[b] = s;
  meet();
}
#ifdef CLOCK // cycles a stage, by the line it stands in
#define TOOK if (me == 0) { long long t_ = clock64(); ((long long *)(g.told + 1))[__LINE__] += t_ - since, since = t_; }
#else
#define TOOK
#endif
#define G g
#define SIZE int
#define ROOM(items) (items)
#define EACH(items) for (int i = me, end_ = (items); i < end_; i += crowd)
#define STAGE(name, items, ...) { EACH(items) name##_(i, __VA_ARGS__); meet(); TOOK }
#define TEAMS(items) for (int i = me / TEAM, sub = me % TEAM, end_ = (items); i < end_; i += crowd / TEAM)
#define TOGETHER(name, items, ...) { TEAMS(items) name##_(i, sub, __VA_ARGS__); meet(); TOOK }
#define ZERO(p, at, words) { int *z_ = (int *)(p) + (at); EACH(words) z_[i] = 0; meet(); TOOK }
#define READ { for (int k_ = 0; k_ < 12; k_++) count[k_] = g.count[k_]; meet(); TOOK }
#define FAIL(why) { told.error = why; return; }
#define LAP(k)
#define SHOW
// A launch of more than a twentieth of a second holds up the screen, and one of two seconds Windows ends.
#define SPELL 100000000ll // cycles
#define RESUME if (Kept &k_ = told.kept; k_.off) { back = known = true, at = k_.at, size = k_.size, held = k_.held, lost_ = k_.lost, again = k_.again, pairs = k_.pairs, near_ = k_.near_, touches = k_.touches, both = k_.both, slot = k_.slot, its = k_.its, span = k_.span, round = k_.round, ahead = k_.ahead, believed = k_.believed, next = k_.next, pace = *g.now, told.kept.off = 0; }
#define PAUSE { if (me == 0) g.meeting[2] = clock64() - began > SPELL; meet(); if (*(volatile int *)&g.meeting[2]) { told.kept = {1, at, size, held, lost_, again, pairs, near_, touches, both, slot, its, span, round, ahead, believed, next}; return; } }
#define WATCH(k)
#define PACE(size, before) { pace = paceFor(size, before, g.frame, g.slide_, g.weight); if (me == 0) *g.now = pace; meet(); }
#define STARTS { starts((int *)sh); TOOK }
#define ACROSS(first) { for (int k_ = 0; k_ < SUMS; k_++) sums[k_] = 0; float line_ = 0, b_ = turning(first, sum[slot], sum[1 - slot]), t_ = reach_(first, scale); if (g.bags) ZERO(g.lean, 0, 2 * g.bags); STAGE(turn, g.n, b_); if (g.cells) { if (g.cells > MANY) EACH(g.cells) inner_(i, 0, 1); else TEAMS(g.cells) inner_(i, sub, TEAM); EACH(g.hangs) hung_(i, 0); meet(); } for (int k_ = me; k_ < (g.n - corners()) * TEAM + touches; k_ += crowd) { int u_, i = mixed(k_, u_); across_(i, u_, touches, t_, sums, line_); } EACH(corners()) acrossCorner_(i, sums); for (int k_ = 0; k_ < 8; k_++) sums[3 + k_] += me % TEAM == k_ ? line_ : 0; put<SUMS>(sums, g.partA, sh), meet(), take<SUMS>(g.partA, gridDim.x, sums); TOOK }
#define GO(first, move) { float t_ = (move) ? way(sums, reach_(first, scale)) : 0; if (move) next = scaled(t_); EACH(g.n - corners() + touches) go_(outer(i), touches, t_, move); went = t_; meet(); TOOK }
#define EASED(up) { TEAMS(g.worn) easeStart_(i, sub, up); meet(); float d_ = EASE_WIDE / EASE_MID; \
  for (int k_ = 0; k_ < EASE; k_++) { float e_ = 1 / (2 * EASE_MID / EASE_WIDE - d_); EACH(touches) easePull_(i, touches); meet(); TEAMS(g.worn) easeMove_(i, sub, e_ * d_, 2 * e_ / EASE_WIDE); meet(); d_ = e_; } \
  EACH(g.worn) easeEnd_(i, up); meet(); }
#define REST { float a_[3] = {0, 0, 0}; TEAMS(g.n - corners()) rest_(outer(i), sub, touches, a_); if (g.hangs) { meet(); if (both) EASED(0); EACH(corners()) downCorner_(i, went, both, a_); meet(); if (both) EASED(1); TEAMS(g.n - corners()) up_(outer(i), sub, both, a_); } put<3>(a_, g.partC, sh), meet(), take<3>(g.partC, gridDim.x, sum[slot]), scale = next; TOOK }
#define DRIFT { float a_[3] = {0, 0, 0}; EACH(g.c) { f4 d = g.d[i]; a_[0] += d.x, a_[1] += d.y, a_[2] += d.z; } put<3>(a_, g.partC, sh), meet(), take<3>(g.partC, gridDim.x, a_); if (me == 0) g.drift[1] = make_float3(a_[0], a_[1], a_[2]) * (1.f / g.c); meet(); TOOK }
#define DRIFTED { if (me == 0) g.drift[0] += g.drift[1]; meet(); }
#define UNDONE { left = sum[slot][0], lost = sum[slot][2]; if (left < pace.enough && lost == 0) { ZERO(G.count, 10, 1); TOGETHER(plots, G.plots, 0); READ; lost = count[10]; } }
#define ITERATE(most) for (int j_ = 0, most_ = (most); j_ < most_; j_++) { int first = its == 0 ? 1 : j_ == 0 ? 3 : 0; ACROSS(first); GO(first, 1); slot = 1 - slot, its++; REST; if ((j_ + 1) % G.chunk == 0 && done()) break; }
F void frame(Told &told, float *sh) {
  float sum[2][3] = {{0, 0, 0}, {0, 0, 0}}, sums[SUMS], scale = 1, next = 1, went = 0;
  const int me = blockIdx.x * 256 + threadIdx.x, crowd = gridDim.x * 256;
  const long long began = clock64();
  long long since = began;
#include "step.inc"
}
extern "C" __global__ void crew() {
  __shared__ float sh[256];
  Told told = *g.told;
  frame(told, sh);
  if (blockIdx.x == 0 && threadIdx.x == 0) *g.told = told;
}
#endif
