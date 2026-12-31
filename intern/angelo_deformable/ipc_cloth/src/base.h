// SPDX-License-Identifier: MIT OR Apache-2.0
// Small vectors and loops whose results do not depend on the thread count.
#pragma once
#include "team.h"
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <vector>

namespace cloth {
inline constexpr double pi = 3.14159265358979323846;

struct V2 {
  double x = 0, y = 0;
};
inline V2 operator+(V2 a, V2 b) { return {a.x + b.x, a.y + b.y}; }
inline V2 operator-(V2 a, V2 b) { return {a.x - b.x, a.y - b.y}; }
inline V2 operator*(V2 a, double s) { return {a.x * s, a.y * s}; }
inline double dot(V2 a, V2 b) { return a.x * b.x + a.y * b.y; }
inline double cross(V2 a, V2 b) { return a.x * b.y - a.y * b.x; }

struct V3 {
  double x = 0, y = 0, z = 0;
  double &operator[](int i) { return (&x)[i]; }
  double operator[](int i) const { return (&x)[i]; }
  V3 &operator+=(V3 b) { return x += b.x, y += b.y, z += b.z, *this; }
  V3 &operator-=(V3 b) { return x -= b.x, y -= b.y, z -= b.z, *this; }
};
inline V3 operator+(V3 a, V3 b) { return a += b; }
inline V3 operator-(V3 a, V3 b) { return a -= b; }
inline V3 operator-(V3 a) { return {-a.x, -a.y, -a.z}; }
inline V3 operator*(V3 a, double s) { return {a.x * s, a.y * s, a.z * s}; }
inline V3 operator*(double s, V3 a) { return a * s; }
inline double dot(V3 a, V3 b) { return a.x * b.x + a.y * b.y + a.z * b.z; }
inline V3 cross(V3 a, V3 b) {
  return {a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x};
}
inline double norm(V3 a) { return std::sqrt(dot(a, a)); }
inline V3 unit(V3 a) {
  double l = norm(a);
  return l > 0 ? a * (1 / l) : V3{};
}

struct M3 {
  double m[9]{};
  M3 &operator+=(const M3 &b) {
    for (int i = 0; i < 9; i++)
      m[i] += b.m[i];
    return *this;
  }
};
inline M3 operator*(const M3 &a, double s) {
  M3 r;
  for (int i = 0; i < 9; i++)
    r.m[i] = a.m[i] * s;
  return r;
}
inline M3 operator+(M3 a, const M3 &b) { return a += b; }
inline V3 operator*(const M3 &a, V3 v) {
  return {a.m[0] * v.x + a.m[1] * v.y + a.m[2] * v.z,
          a.m[3] * v.x + a.m[4] * v.y + a.m[5] * v.z,
          a.m[6] * v.x + a.m[7] * v.y + a.m[8] * v.z};
}
inline M3 outer(V3 a, V3 b) {
  return {{a.x * b.x, a.x * b.y, a.x * b.z, a.y * b.x, a.y * b.y, a.y * b.z,
           a.z * b.x, a.z * b.y, a.z * b.z}};
}
inline M3 eye(double s) { return {{s, 0, 0, 0, s, 0, 0, 0, s}}; }
inline M3 transposed(const M3 &a) {
  return {{a.m[0], a.m[3], a.m[6], a.m[1], a.m[4], a.m[7], a.m[2], a.m[5],
           a.m[8]}};
}
// Symmetric positive definite input.
// Inverse of a symmetric matrix by its factors L D L'. False if it is not
// positive. Determinants would lose the small part next to a stiff contact.
inline bool inverse(const M3 &a, M3 &out) {
  double d0 = a.m[0], l1 = a.m[3] / d0, l2 = a.m[6] / d0;
  double d1 = a.m[4] - l1 * a.m[3], c = a.m[7] - l2 * a.m[3], l3 = c / d1;
  double d2 = a.m[8] - l2 * a.m[6] - l3 * c;
  if (!(d0 > 0 && d1 > 0 && d2 > 0))
    return false;
  double u1 = -l1, u3 = -l3, u2 = l1 * l3 - l2; // rows of the inverse of L
  auto &m = out.m;
  m[8] = 1 / d2;
  m[7] = m[5] = u3 / d2;
  m[6] = m[2] = u2 / d2;
  m[4] = 1 / d1 + u3 * u3 / d2;
  m[3] = m[1] = u1 / d1 + u3 * u2 / d2;
  m[0] = 1 / d0 + u1 * u1 / d1 + u2 * u2 / d2;
  return true;
}

// f(i) for every i below n, all about the same work. Up to `grain` of them are not worth sharing.
template <class F> void each(int64_t n, F f, int grain = 256) {
  int threads = Team::here ? Team::here->size() : 1;
  deal(n, n > grain ? (n + 4 * threads - 1) / (4 * threads) : std::max<int64_t>(n, 1), f);
}
// Sum in fixed blocks, then over the blocks in order.
template <class F> double sum(int64_t n, F f) {
  constexpr int64_t block = 512;
  int64_t k = (n + block - 1) / block;
  static thread_local std::vector<double> part;
  part.assign(k, 0);
  double *p = part.data();
  each(k, [&](int64_t b) {
    double s = 0;
    for (int64_t i = b * block; i < std::min(n, (b + 1) * block); i++)
      s += f(i);
    p[b] = s;
  }, 2);
  double s = 0;
  for (int64_t b = 0; b < k; b++)
    s += p[b];
  return s;
}
template <class F> double largest(int64_t n, F f) {
  constexpr int64_t block = 512;
  std::vector<double> part((n + block - 1) / block);
  each(part.size(), [&](int64_t b) {
    for (int64_t i = b * block; i < std::min(n, (b + 1) * block); i++)
      part[b] = std::max(part[b], f(i));
  }, 2);
  double m = 0;
  for (double p : part)
    m = std::max(m, p);
  return m;
}
} // namespace cloth
