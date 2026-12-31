// SPDX-License-Identifier: MIT OR Apache-2.0
// The stages of a step on a card, a launch each. All that they do stands in strand.h and stages.h.
#define HAIR_FN __device__ __forceinline__
#define HERE
#define THERE
#define ADD(p, v) atomicAdd(p, v)
#define PAIRS
#define ADD2(p, a, b) atomicAdd((unsigned long long *)(p), (unsigned long long)((long long)(b) * 4294967296ll + (a)))
namespace hair {
HAIR_FN float pick(bool c, float a, float b) { return c ? a : b; }
HAIR_FN float root(float a) { return sqrtf(a); }
HAIR_FN float most(float a, float b) { return fmaxf(a, b); }
HAIR_FN float least(float a, float b) { return fminf(a, b); }
}
#include "stages.h"
using namespace hair;
#define STAGE(name) extern "C" __global__ void name(const World w)
#define HAIR int hair = blockIdx.x * blockDim.x + threadIdx.x; if (hair >= w.hairs) return;
#define CELLS int c = blockIdx.x * blockDim.x + threadIdx.x; if (c >= w.nx * w.ny * w.nz) return;

STAGE(begin_) { HAIR begin(w, moves<float>(w, hair / w.lanes, hair % w.lanes, w.lanes)); }
STAGE(lay_) { HAIR lay(w, hair); }
STAGE(settle_) { CELLS settle(w, c); }
STAGE(push_) { CELLS push(w, c); }
STAGE(meet_) { HAIR meet(w, hair); }
STAGE(touch_) { int i = blockIdx.x * blockDim.x + threadIdx.x; if (i < w.touches) touch(w, i); }
STAGE(solve_) {
  HAIR
  Moves<float> m = moves<float>(w, hair / w.lanes, hair % w.lanes, w.lanes);
  int k = 0;
  float far, part = 0;
  do weigh(w, hair), far = sweep(m.s, w.h, w.loss, part);
  while (++k < ROUNDS && !(far < w.enough));
  finish(w, m, far);
  atomicAdd(w.tally, k);
  if (!(far < w.enough)) atomicAdd(w.tally + 1, 1);
}
STAGE(look_) {
  HAIR
  int in = 0;
  for (int j = 1; j < w.count[hair]; j++) { Skin s; F3 x = get(w.x, w, hair, j); if (skin(w, x, x, s, 0, 0) && s.far < 0) in++; }
  if (in) atomicAdd(w.tally + 2, in);
}
// Numbers from one place to another.
extern "C" __global__ void keep_(float *to, const float *from, unsigned long long n) {
  unsigned long long i = (unsigned long long)blockIdx.x * blockDim.x + threadIdx.x;
  if (i < n) to[i] = from[i];
}
