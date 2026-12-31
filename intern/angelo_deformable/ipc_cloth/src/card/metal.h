// SPDX-License-Identifier: MIT OR Apache-2.0
// What kernels.cu needs to be read by Metal's compiler: CUDA's words, and two floats where it has a double.
#pragma once
#include <metal_stdlib>
#define half half_ // a type here
#define float2 pair2 // its two numbers can be passed by reference
struct pair2 { float x, y; };
#define double3 real3
typedef unsigned long u64;
typedef long i64;
typedef metal::float3 float3;
typedef metal::float4 float4;
typedef metal::int2 int2;
typedef metal::int3 int3;
typedef metal::int4 int4;

// A double as the sum of two floats, the second below the last digit of the first: 48 bits. Sums and products after Dekker and Knuth.
#pragma METAL fp math_mode(safe)
#pragma METAL fp contract(off)
#define D static inline
struct real {
  float h, l;
  real() thread = default;
  real(float a) thread : h(a), l(0) {}
  real(int a) thread : h(float(a)), l(float(a - int(h))) {}
  real(float a, float b) thread : h(a), l(b) {}
  explicit real(long a) thread : h(float(a)), l(float(a - long(h))) {}
  explicit operator float() const thread { return h + l; }
  explicit operator float() const device { return h + l; }
  explicit operator long() const thread { return long(h) + long(l); }
};
D real quick(float a, float b) { float s = a + b; return real(s, b - (s - a)); } // a is the larger
D real two(float a, float b) { float s = a + b, z = s - a; return real(s, (a - (s - z)) + (b - z)); }
D real operator+(real a, real b) {
  real s = two(a.h, b.h), t = two(a.l, b.l);
  s = quick(s.h, s.l + t.h);
  return quick(s.h, s.l + t.l);
}
D real operator-(real a) { return real(-a.h, -a.l); }
D real operator-(real a, real b) { return a + -b; }
D real operator*(real a, real b) {
  float p = a.h * b.h, e = metal::fma(a.h, b.h, -p);
  e = metal::fma(a.h, b.l, e), e = metal::fma(a.l, b.h, e);
  return quick(p, e);
}
D real operator/(real a, real b) {
  float q = a.h / b.h;
  real r = a - b * real(q);
  float p = r.h / b.h;
  r = r - b * real(p);
  return quick(q, p) + real(r.h / b.h);
}
#define BOTH(op) D real operator op(real a, float b) { return a op real(b); } D real operator op(float a, real b) { return real(a) op b; } D real operator op(real a, int b) { return a op real(b); }
BOTH(+) BOTH(-) BOTH(*) BOTH(/)
#undef BOTH
D bool operator<(real a, real b) { return a.h < b.h || (a.h == b.h && a.l < b.l); }
D bool operator>(real a, real b) { return b < a; }
D bool operator<=(real a, real b) { return a.h < b.h || (a.h == b.h && a.l <= b.l); }
D bool operator>=(real a, real b) { return b <= a; }
D bool operator==(real a, real b) { return a.h == b.h && a.l == b.l; }
#define SIDES(op) D bool operator op(real a, float b) { return a op real(b); } D bool operator op(float a, real b) { return real(a) op b; } D bool operator op(real a, int b) { return a op real(b); }
SIDES(<) SIDES(>) SIDES(<=) SIDES(>=) SIDES(==)
#undef SIDES
D real root(real a) {
  if (!(a.h > 0)) return real(0.f);
  float s = metal::sqrt(a.h);
  return quick(s, (a - real(s) * real(s)).h / (2 * s));
}
D float expm1_(float x) { // near 0 its series, to the last digit but one
  float s = x * (1 + x * (1 / 2.f + x * (1 / 6.f + x * (1 / 24.f + x * (1 / 120.f + x * (1 / 720.f + x / 5040.f))))));
  return metal::fabs(x) < .5f ? s : metal::fast::exp(x) - 1;
}
// From here on as the compiler likes it, as long as no number and too large stay what they are: a third less time.
#pragma METAL fp contract(fast)
#pragma METAL fp math_mode(relaxed)
struct double3 { real x, y, z; };
D double3 operator+(double3 a, double3 b) { return {a.x + b.x, a.y + b.y, a.z + b.z}; }
D double3 operator-(double3 a, double3 b) { return {a.x - b.x, a.y - b.y, a.z - b.z}; }
D double3 operator*(double3 a, real s) { return {a.x * s, a.y * s, a.z * s}; }
#undef D
#define double real

#define make_int2 int2
#define make_int4 int4
#define make_float2(...) (pair2{__VA_ARGS__})
#define make_float3 float3
#define make_float4 float4
#define make_double3(...) (double3{__VA_ARGS__})
#define __float_as_int as_type<int>
#define __float_as_uint as_type<unsigned>
#define __int_as_float as_type<float>
#define __uint_as_float as_type<float>
#define printf(...)
#define F
#define OPERATOR friend
#define HERE thread
#define THERE device

// How things lie in memory, as the host lays them: numbers in threes without a gap.
template <class T> struct Lies { typedef T type; };
template <> struct Lies<float3> { typedef metal::packed_float3 type; };
template <> struct Lies<int3> { typedef metal::packed_int3 type; };
#define WIDE(k) alignas(k)
#define WITHIN static inline
#define PTR(t, name) device Lies<t>::type *name;

// An argument of a kernel: a float, an int, or a number that the host doesn't know yet, a counter as it was when it was read, and so much more.
struct Word { uint bits, kind; int more; };
struct Number {
  float real_;
  int whole;
  operator float() const thread { return real_; }
  operator int() const thread { return whole; }
};
template <class G> static inline Number given(constant G &g, constant Word &w) {
  if (w.kind == 0) return {as_type<float>(w.bits), int(as_type<float>(w.bits))};
  int k = w.kind == 1 ? int(w.bits) : g.seen[w.bits >> 4].count[w.bits & 15] + w.more;
  return {float(k), k};
}
