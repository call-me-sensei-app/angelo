// SPDX-License-Identifier: MIT OR Apache-2.0
// What strand.h needs of a number: here one, or eight side by side.
#pragma once
#include <cmath>
#include <cstdint>

namespace hair {
enum { LANES = 8 };

template <class T> inline T pick(bool c, T a, T b) { return c ? a : b; }
inline float root(float a) { return std::sqrt(a); }
inline double root(double a) { return std::sqrt(a); }
inline float most(float a, float b) { return a > b ? a : b; }
inline double most(double a, double b) { return a > b ? a : b; }
inline float least(float a, float b) { return a < b ? a : b; }
inline double least(double a, double b) { return a < b ? a : b; }

#if defined(_MSC_VER) && !defined(__clang__)
struct I8 {
  int32_t v[LANES]{};
  int32_t &operator[](int i) { return v[i]; }
  int32_t operator[](int i) const { return v[i]; }
};
struct F8 {
  float v[LANES]{};
  F8() = default;
  explicit F8(float s) { for (int i = 0; i < LANES; i++) v[i] = s; }
  float &operator[](int i) { return v[i]; }
  float operator[](int i) const { return v[i]; }
};
static_assert(sizeof(F8) == sizeof(float) * LANES, "F8 must pack 8 contiguous floats");
inline F8 operator-(F8 a) { F8 r; for (int i = 0; i < LANES; i++) r.v[i] = -a.v[i]; return r; }
#define HAIR_F8_BIN(OP) \
  inline F8 operator OP(F8 a, F8 b) { F8 r; for (int i = 0; i < LANES; i++) r.v[i] = a.v[i] OP b.v[i]; return r; } \
  inline F8 operator OP(F8 a, float b) { F8 r; for (int i = 0; i < LANES; i++) r.v[i] = a.v[i] OP b; return r; } \
  inline F8 operator OP(float a, F8 b) { F8 r; for (int i = 0; i < LANES; i++) r.v[i] = a OP b.v[i]; return r; }
HAIR_F8_BIN(+) HAIR_F8_BIN(-) HAIR_F8_BIN(*) HAIR_F8_BIN(/)
#undef HAIR_F8_BIN
#define HAIR_F8_CMP(OP) \
  inline I8 operator OP(F8 a, F8 b) { I8 r; for (int i = 0; i < LANES; i++) r.v[i] = (a.v[i] OP b.v[i]) ? -1 : 0; return r; } \
  inline I8 operator OP(F8 a, float b) { I8 r; for (int i = 0; i < LANES; i++) r.v[i] = (a.v[i] OP b) ? -1 : 0; return r; } \
  inline I8 operator OP(float a, F8 b) { I8 r; for (int i = 0; i < LANES; i++) r.v[i] = (a OP b.v[i]) ? -1 : 0; return r; }
HAIR_F8_CMP(<) HAIR_F8_CMP(>) HAIR_F8_CMP(<=) HAIR_F8_CMP(>=)
#undef HAIR_F8_CMP
inline F8 pick(I8 c, F8 a, F8 b) { F8 r; for (int i = 0; i < LANES; i++) r.v[i] = c.v[i] ? a.v[i] : b.v[i]; return r; }
inline F8 most(F8 a, F8 b) { F8 r; for (int i = 0; i < LANES; i++) r.v[i] = a.v[i] > b.v[i] ? a.v[i] : b.v[i]; return r; }
inline F8 least(F8 a, F8 b) { F8 r; for (int i = 0; i < LANES; i++) r.v[i] = a.v[i] < b.v[i] ? a.v[i] : b.v[i]; return r; }
inline F8 root(F8 a) { F8 r; for (int i = 0; i < LANES; i++) r.v[i] = std::sqrt(a.v[i]); return r; }
#else
typedef float F8 __attribute__((vector_size(32)));
typedef int32_t I8 __attribute__((vector_size(32)));
inline F8 pick(I8 c, F8 a, F8 b) { return c ? a : b; }
inline F8 most(F8 a, F8 b) { return a > b ? a : b; }
inline F8 least(F8 a, F8 b) { return a < b ? a : b; }
inline F8 root(F8 a) {
  F8 r;
#pragma omp simd
  for (int i = 0; i < LANES; i++) r[i] = std::sqrt(a[i]);
  return r;
}
#endif
} // namespace hair
