// SPDX-License-Identifier: MIT OR Apache-2.0
// kernels.cu for Apple's graphics. Its text stands inside of a struct that has what CUDA has everywhere: g and the number of the thread.
// Threads of different groups can't wait for each other here, so every stage is a dispatch and the order of step.inc runs on the
// host, see device.inc. The iterations are given in advance, and those after the last one that is needed return at once.
#include "metal.h"
#include "layout.h"
struct Kernels {
  constant Device &g;
  struct Index { int x; };
  Index threadIdx, blockIdx;
  uint own; // number in the SIMD group, which is that in the group modulo 32
  bool listing; // the first round of shorten says which pairs the next ones need

  template <class T> T __shfl_xor_sync(unsigned, T s, int o) { return metal::simd_shuffle_xor(s, ushort(o)); }
  template <class T> T __shfl_sync(unsigned, T s, int from, int wide) { return metal::simd_shuffle(s, ushort((own & ~uint(wide - 1)) | uint(from))); }
  float max(float a, float b) { return metal::fmax(a, b); }
  float min(float a, float b) { return metal::fmin(a, b); }
  int max(int a, int b) { return metal::max(a, b); }
  int min(int a, int b) { return metal::min(a, b); }
  real max(real a, real b) { return a < b ? b : a; }
  real min(real a, real b) { return b < a ? b : a; }
  float sqrtf(float a) { return metal::fast::sqrt(a); }
  real sqrt(real a) { return root(a); }
  float fabsf(float a) { return metal::fabs(a); }
  float logf(float a) { return metal::fast::log(a); }
  float expm1f(float a) { return expm1_(a); }
  float rintf(float a) { return metal::rint(a); }
  float floorf(float a) { return metal::floor(a); }
  float fmaf(float a, float b, float c) { return metal::fma(a, b, c); }
  float atan2f(float a, float b) { return metal::atan2(a, b); }
  int ilogbf(float a) { return metal::ilogb(a); }
#define EASY metal::memory_order_relaxed
  int atomicAdd(device int *p, int v) { return metal::atomic_fetch_add_explicit((device metal::atomic_int *)p, v, EASY); }
  int atomicMax(device int *p, int v) { return metal::atomic_fetch_max_explicit((device metal::atomic_int *)p, v, EASY); }
  unsigned atomicMin(device unsigned *p, unsigned v) { return metal::atomic_fetch_min_explicit((device metal::atomic_uint *)p, v, EASY); }
  // Of 64 bits by halves. A sum: whoever makes the lower one run over carries.
  void atomicAdd(device unsigned long *p, unsigned long v) {
    device metal::atomic_uint *half_ = (device metal::atomic_uint *)p;
    uint low_ = uint(v), was = metal::atomic_fetch_add_explicit(half_, low_, EASY);
    metal::atomic_fetch_add_explicit(half_ + 1, uint(v >> 32) + uint(was + low_ < was), EASY);
  }
  unsigned atomicCAS(device unsigned *p, unsigned was, unsigned k) {
    const unsigned hoped = was;
    while (!metal::atomic_compare_exchange_weak_explicit((device metal::atomic_uint *)p, &was, k, EASY, EASY) && was == hoped); // it may fail for nothing
    return was;
  }

#include "kernels.cu"

  // ---- what CUDA's crew does by itself
  bool over_() { return g.loop->asked == 2 || (g.loop->asked == 1 && g.count[10] == 0); } // the iterations are through
  void raise(int from, int count) { // boxes of the trees' nodes that are all equally high
    ITEM
    if (i >= count) return;
    climb(g.rung[from + i]);
  }
  void climb(int k) {
    f4 a = g.lo[k + 1], b = g.lo[g.node[k].z], c = g.hi[k + 1], d = g.hi[g.node[k].z];
    g.lo[k] = metal::fmin(a, b), g.hi[k] = metal::fmax(c, d);
  }
  void top(constant Word *w) { // the last rungs, in one group
#pragma nounroll
    for (int r = 1; r < int(w[0].bits); r++) {
      int from = w[r].bits, count = w[r + 1].bits - from;
      for (int i = threadIdx.x; i < count; i += 256) climb(g.rung[from + i]);
      metal::threadgroup_barrier(metal::mem_flags::mem_device);
    }
  }
  // Sums over many groups. Each SIMD group writes its own, one group adds them up: a barrier in between would hold all its threads
  // until the last one is there, and took a fifth of the time.
  void put(float3 a, device float *out) {
    a = metal::simd_sum(a);
    if (own == 0) out += (blockIdx.x * 8 + (threadIdx.x >> 5)) * 3, out[0] = a.x, out[1] = a.y, out[2] = a.z;
  }
  // The rows of two launches, the second from `other` on: where they end may differ from time to time, what is added to what may not.
  template <int K> void take(const device float *in, int blocks, int more, thread float *s, threadgroup float *sh) { // in one group
    for (int k = 0; k < K; k++) s[k] = 0;
    for (int part = 0; part < 2; part++) {
      const device float *from = part ? in + 8 * touchRows() * K : in;
      for (int b = threadIdx.x, end = 8 * (part ? more : blocks); b < end; b += 256) {
        const device float *row = from + b * K;
#pragma unroll
        for (int k = 0; k < K; k++) s[k] += row[k];
      }
    }
#pragma unroll
    for (int k = 0; k < K; k++) {
      s[k] = metal::simd_sum(s[k]);
      if (own == 0) sh[(threadIdx.x >> 5) * K + k] = s[k];
    }
    metal::threadgroup_barrier(metal::mem_flags::mem_threadgroup);
#pragma unroll
    for (int k = 0; k < K; k++) {
      s[k] = 0;
#pragma unroll
      for (int w = 0; w < 8; w++) s[k] += sh[w * K + k];
    }
  }
  // Of a body most is held and has no part in the iterations, so they go over all points of the cloth and then this list.
  void wake() {
    ITEM
    int s = metal::simd_sum(int(i < g.n - g.c && !g.held[g.c + i]));
    if (own == 0) metal::atomic_fetch_add_explicit((device metal::atomic_int *)&g.blockCount[blockIdx.x], s, EASY);
  }
  void waken(threadgroup float *sh_) {
    threadgroup int *sh = (threadgroup int *)sh_;
    ITEM
    int mine = i < g.n - g.c && !g.held[g.c + i], s = 0, warp = threadIdx.x >> 5;
    for (int b = threadIdx.x; b < blockIdx.x; b += 256) s += g.blockCount[b];
    int before = metal::simd_prefix_exclusive_sum(mine), all = metal::simd_sum(mine);
    s = metal::simd_sum(s);
    if (own == 0) sh[warp] = all, sh[8 + warp] = s;
    metal::threadgroup_barrier(metal::mem_flags::mem_threadgroup);
    for (int w = 0; w < 8; w++) before += sh[8 + w] + (w < warp ? sh[w] : 0);
    if (mine) g.awake[before] = g.c + i;
    if (i == g.n - g.c - 1) g.count[12] = before + mine;
  }
  void unstick(int touches) {
    ITEM
    if (i < touches && g.taken[i] >= 0) g.stuckKey[2 * g.taken[i]] = 0;
  }
  void shortenFirst(int pairs, float roomy, int all, int still) {
    listing = true;
    ITEM shorten_(i, pairs, roomy, all, still);
  }
  void shortenAgain(int pairs, float roomy, int all, int still) {
    ITEM
    if (i < pairs) shortenPair(g.needy[i], roomy, all, still);
  }
  int moving(int k) { return k < g.c ? k : k - g.c < g.count[12] ? g.awake[k - g.c] : g.n; }
#define MOVERS int sub = threadIdx.x % TEAM, i = moving(outer((blockIdx.x * 256 + threadIdx.x) / TEAM));
  // Rows of partA and partC: corners of cubes, all other points, and from there on touches.
  int cornerRows() { return (corners() + 255) / 256; }
  int touchRows() { return (g.n * TEAM + 255) / 256 + 1; }
  void turn(int first) { // beside `judged`: if that ends it nobody needs what this writes
    if (g.loop->asked == 2) return;
    int i = moving(blockIdx.x * 256 + threadIdx.x);
    device Loop &l = *g.loop;
    float a[3], b[3];
    for (int k = 0; k < 3; k++) a[k] = l.sum[l.slot][k], b[k] = l.sum[1 - l.slot][k];
    turn_(i, turning(first, a, b));
  }
  void inner() {
    if (over_()) return;
    CREWMAN
    inner_(i, sub, TEAM);
  }
  void innerMany() {
    if (over_()) return;
    ITEM
    inner_(i, 0, 1);
  }
  void hung() {
    if (over_()) return;
    ITEM
    hung_(i, 0);
  }
  // Points and touches by themselves: in one kernel each would wait in the registers of the other.
  void across(int first) {
    if (over_()) return;
    MOVERS
    float a[3] = {0, 0, 0}, line = 0;
    if (i < g.n) acrossPoint(i, sub, reach_(first, g.loop->scale), a, line);
    float3 s = metal::simd_sum(float3(a[0], a[1], a[2]));
    line += metal::simd_shuffle_xor(line, ushort(8)), line += metal::simd_shuffle_xor(line, ushort(16)); // four teams
    device float *out = g.partA + ((cornerRows() + blockIdx.x) * 8 + (threadIdx.x >> 5)) * SUMS;
    if (own == 0) out[0] = s.x, out[1] = s.y, out[2] = s.z;
    if (own < TEAM) out[3 + own] = line;
  }
  void acrossCorner() {
    if (over_()) return;
    ITEM
    float a[3] = {0, 0, 0};
    acrossCorner_(i, a);
    a[0] = metal::simd_sum(a[0]), a[2] = metal::simd_sum(a[2]);
    device float *out = g.partA + (blockIdx.x * 8 + (threadIdx.x >> 5)) * SUMS;
    if (own < SUMS) out[own] = own == 0 ? a[0] : own == 2 ? a[2] : 0;
  }
  void between(int first, int touches) {
    if (over_()) return;
    ITEM
    float a[SUMS];
    for (int k = 0; k < SUMS; k++) a[k] = 0;
    if (i < touches) acrossTouch(i, reach_(first, g.loop->scale), a);
    float3 s = metal::simd_sum(float3(a[0], a[1], a[2]));
    float4 p = metal::simd_sum(float4(a[3], a[4], a[5], a[6])), q = metal::simd_sum(float4(a[7], a[8], a[9], a[10]));
    device float *out = g.partA + ((touchRows() + blockIdx.x) * 8 + (threadIdx.x >> 5)) * SUMS;
    if (own == 0) out[0] = s.x, out[1] = s.y, out[2] = s.z, out[3] = p.x, out[4] = p.y, out[5] = p.z, out[6] = p.w, out[7] = q.x, out[8] = q.y, out[9] = q.z, out[10] = q.w;
  }
  void line(int first, int blocks, int more, threadgroup float *sh) { // how far
    if (over_()) return;
    float a[SUMS];
    take<SUMS>(g.partA, blocks, more, a, sh);
    if (threadIdx.x) return;
    float t = way(a, reach_(first, g.loop->scale));
    g.loop->go = t, g.loop->next = scaled(t);
  }
  void go(int points, int touches, int move) { // so many places for points, then the touches
    if (move && over_()) return;
    int k = blockIdx.x * 256 + threadIdx.x, i = k < points ? moving(outer(k)) : g.n + k - points;
    if (k < points && i == g.n) return;
    go_(i, touches, move ? g.loop->go : 0, move);
  }
  void rest(int touches, int move) {
    if (move && over_()) return;
    MOVERS
    float a[3] = {0, 0, 0};
    rest_(i, sub, touches, a);
    if (!g.hangs) put(float3(a[0], a[1], a[2]), g.partC);
  }
  void easeStart(int move, int up) {
    if (move && over_()) return;
    CREWMAN
    easeStart_(i, sub, up);
  }
  void easePull(int move, int touches) {
    if (move && over_()) return;
    ITEM
    easePull_(i, touches);
  }
  void easeMove(int move, float again, float more) {
    if (move && over_()) return;
    CREWMAN
    easeMove_(i, sub, again, more);
  }
  void easeEnd(int move, int up) {
    if (move && over_()) return;
    ITEM
    easeEnd_(i, up);
  }
  void downCorner(int move, int both) {
    if (move && over_()) return;
    ITEM
    float a[3] = {0, 0, 0};
    downCorner_(i, move ? g.loop->go : 0, both, a);
    put(float3(a[0], a[1], a[2]), g.partC);
  }
  // How the cloth moves as a whole.
  void drift() {
    ITEM
    float a[3] = {0, 0, 0};
    if (i < g.c) a[0] = g.d[i].x, a[1] = g.d[i].y, a[2] = g.d[i].z;
    put(float3(a[0], a[1], a[2]), g.partC);
  }
  void drifting(int blocks, threadgroup float *sh) {
    float a[3];
    take<3>(g.partC, blocks, 0, a, sh);
    if (threadIdx.x == 0) g.drift[1] = float3(a[0], a[1], a[2]) * (1.f / g.c);
  }
  void drifted() {
    if (blockIdx.x == 0 && threadIdx.x == 0) g.drift[0] = float3(g.drift[0]) + float3(g.drift[1]);
  }
  void up(int move, int both) {
    if (move && over_()) return;
    MOVERS
    float a[3] = {0, 0, 0};
    up_(i, sub, both, a);
    put(float3(a[0], a[1], a[2]), g.partC + 24 * cornerRows());
  }
  // What is left. ask: whether that may be the end, which the plots have the last word on.
  void left(int move, int ask, int blocks, int more, threadgroup float *sh) {
    device Loop &l = *g.loop;
    if (move && over_()) {
      if (threadIdx.x == 0) l.asked = 2;
      return;
    }
    float a[3];
    take<3>(g.partC, blocks, more, a, sh);
    if (threadIdx.x) return;
    if (move) l.slot = 1 - l.slot, l.its++; else l.believed = l.left, l.round = l.its;
    for (int k = 0; k < 3; k++) l.sum[l.slot][k] = a[k];
    l.scale = l.next, l.left = a[0], l.lost = a[2];
    l.asked = ask && a[0] < g.now->enough && a[2] == 0;
    g.count[10] = 0;
  }
  void judged() { // the plots, where they are asked
    if (g.loop->asked == 1) plots(0);
  }
  // The host reads, and has guessed what: nothing (sure 0), or which counters are 0, that pairs and touches have room in what it
  // launches for them, that the iterations are over and were few. Where it is wrong all that follows stands still.
  void note(int r, int sure, int none, int crowd, int room0, int room1, int room3, int room6, int room12, int over, int few) {
    if (blockIdx.x || threadIdx.x) return;
    device Loop &l = *g.loop;
    device Seen &s = g.seen[r];
    int k = 0, c[13];
    for (int j = 0; j < 13; j++) c[j] = g.count[j], s.count[j] = c[j];
    s.left = l.left, s.believed = l.believed, s.its = l.its, s.over = over_(), s.turns = l.its - l.round;
    if (sure) {
      for (int j = 0; j < 12; j++) if (0xA90 >> j & 1) if ((c[j] == 0) != bool(none >> j & 1)) k |= 1 << j;
      if (c[2] && none & 4) k |= 4; // that it takes one round less does no harm
      if (CROWD_OF(c[0], c[1], g.n, g.maxPairs, g.maxTouch - g.ties) != crowd) k |= 1;
      if (c[0] > room0 || c[1] > room1 || c[3] > room3 || c[6] > room6 || c[12] > room12) k |= 2;
      if (over && !over_()) k |= 8;
      if (few < 2 && int(3 * l.its < g.easy) != few) k |= 32;
    }
    s.strayed = k;
    if (k) l.halt = 1;
  }
  void pace(float h, float inert, float eps, float enough, float before, float size, int fresh) {
    if (blockIdx.x || threadIdx.x) return;
    *g.now = Pace{h, inert, eps, enough, before, size};
    device Loop &l = *g.loop;
    l.slot = l.its = l.asked = 0, l.left = l.lost = l.believed = 0;
    if (fresh) {
      l.scale = l.next = 1;
      for (int k = 0; k < 6; k++) l.sum[k / 3][k % 3] = 0;
    }
  }
  void tallyBlocks(threadgroup float *sh_) { // touches of 256 points each
    threadgroup int *sh = (threadgroup int *)sh_;
    ITEM
    int s = metal::simd_sum(i < g.n ? g.cnt[i] : 0);
    if (own == 0) sh[threadIdx.x >> 5] = s;
    metal::threadgroup_barrier(metal::mem_flags::mem_threadgroup);
    if (threadIdx.x) return;
    s = 0;
    for (int w = 0; w < 8; w++) s += sh[w];
    g.blockCount[blockIdx.x] = s;
  }
  void tallyStarts(threadgroup float *sh_) {
    threadgroup int *sh = (threadgroup int *)sh_;
    ITEM
    int mine = i < g.n ? g.cnt[i] : 0, s = 0, warp = threadIdx.x >> 5;
    for (int b = threadIdx.x; b < blockIdx.x; b += 256) s += g.blockCount[b];
    int before = metal::simd_prefix_exclusive_sum(mine), all = metal::simd_sum(mine);
    s = metal::simd_sum(s);
    if (own == 0) sh[warp] = all, sh[8 + warp] = s;
    metal::threadgroup_barrier(metal::mem_flags::mem_threadgroup);
    for (int w = 0; w < 8; w++) before += sh[8 + w] + (w < warp ? sh[w] : 0);
    if (i < g.n) g.from[i] = before, g.cnt[i] = before;
    if (i == g.n - 1) g.from[g.n] = before + mine;
  }
};

#define GIVEN constant Device &g [[buffer(0)]], constant Word *w [[buffer(1)]], uint tid [[thread_index_in_threadgroup]], uint group [[threadgroup_position_in_grid]], uint lane [[thread_index_in_simdgroup]]
#define SHARED threadgroup float *sh [[threadgroup(0)]]
#define ME (Kernels{g, {int(tid)}, {int(group)}, lane, false})
#define ON if (g.loop->halt) return
#define W(k) given(g, w[k])
#define K0(name) kernel void name(GIVEN) { ON; ME.name(); }
#define K1(name) kernel void name(GIVEN) { ON; ME.name(W(0)); }
#define K2(name) kernel void name(GIVEN) { ON; ME.name(W(0), W(1)); }
#define K3(name) kernel void name(GIVEN) { ON; ME.name(W(0), W(1), W(2)); }
#define K4(name) kernel void name(GIVEN) { ON; ME.name(W(0), W(1), W(2), W(3)); }
#define S0(name) kernel void name(GIVEN, SHARED) { ON; ME.name(sh); }
#define S1(name) kernel void name(GIVEN, SHARED) { ON; ME.name(W(0), sh); }
#define S2(name) kernel void name(GIVEN, SHARED) { ON; ME.name(W(0), W(1), sh); }
#define S3(name) kernel void name(GIVEN, SHARED) { ON; ME.name(W(0), W(1), W(2), sh); }
#define S4(name) kernel void name(GIVEN, SHARED) { ON; ME.name(W(0), W(1), W(2), W(3), sh); }
K3(begin) K1(blow) K2(boxes) K1(roomy) K1(refit) K2(raise) K1(clean) K1(search) K2(spans) K1(caught) K1(stays) K2(ties) K1(crammed) K3(place) K1(owners) K1(ownersFill)
K1(touchUp) K1(stick) K1(tally) K1(tallyFill) K1(settle) K2(merge) K1(bunches) K1(rubPoints) K1(rubTouches) K4(shortenFirst) K4(shortenAgain) K1(settleAllow) K1(plots) K1(finish) K1(places) K1(strains)
K1(means) K1(tensions) K1(volumes) K1(flocks) K1(cubes) K1(handed) K1(forces) K1(meetings) K0(wake) K1(unstick) K1(turn) K0(inner) K0(innerMany) K0(hung) K0(acrossCorner) K2(downCorner) K1(forcesCorner) K3(go) K0(judged) K2(easeStart) K2(easePull) K3(easeMove) K2(easeEnd) K0(drift) K0(drifted)
S0(tallyBlocks) S0(tallyStarts) S0(waken) K1(across) K2(between) S3(line) K2(rest) K2(up) S4(left) S1(drifting)
kernel void top(GIVEN) { ON; ME.top(w); }
kernel void pace(GIVEN) { ON; ME.pace(W(0), W(1), W(2), W(3), W(4), W(5), W(6)); }
kernel void note(GIVEN) { ON; ME.note(W(0), W(1), W(2), W(3), W(4), W(5), W(6), W(7), W(8), W(9), W(10)); }
struct Place { device uint *p; device int *halt; };
kernel void fill(constant Place &to [[buffer(0)]], constant Word *w [[buffer(1)]], uint i [[thread_position_in_grid]]) { if (*to.halt) return;
  for (uint k = 16 * i; k < metal::min(16 * i + 16, w[0].bits); k++) to.p[k] = 0;
}
// Between frames.
kernel void inside(GIVEN) { ME.inside(W(0)); }
kernel void crease(GIVEN) { ME.crease(W(0)); }
