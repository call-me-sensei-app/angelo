// SPDX-License-Identifier: MIT OR Apache-2.0
// From drawn points to a rod: frames along it, and the curl at rest that holds it as it is drawn.
#pragma once
#include "strand.h"
#include <algorithm>
#include <cmath>
#include <vector>

namespace hair {
using D3 = V3<double>;
inline D3 unit(D3 a) { double n = std::sqrt(dot(a, a)); return n > 0 ? a * (1 / n) : D3{0, 0, 1}; }

// The smallest turn that brings one direction to another, before the frame q.
inline Q4<double> bent(D3 from, D3 to, Q4<double> q) {
  D3 c = cross(from, to);
  double w = 1 + dot(from, to);
  if (w < 1e-9) { // straight back: about any axis across
    c = unit(cross(from, std::abs(from.x) < .7 ? D3{1, 0, 0} : D3{0, 1, 0}));
    w = 0;
  }
  return unit(Q4<double>{c.x, c.y, c.z, w} * q);
}

// Frames without twist, the first one that of the skin: its axis goes along the first segment. n points, q for each.
inline void frames(const D3 *x, int n, Q4<double> *q) {
  D3 d = unit(x[1] - x[0]);
  q[0] = bent({0, 0, 1}, d, {0, 0, 0, 1});
  q[1] = q[0];
  for (int i = 2; i < n; i++) {
    D3 to = unit(x[i] - x[i - 1]);
    q[i] = bent(d, to, q[i - 1]);
    d = to;
  }
}

// Joint i sits after point i. weight: N on each point. hold: how much of what the weight does to the drawn hair is taken into the rest shape;
// limit: most that it may turn a joint, for each metre. A long soft hair isn't held up by a tight curl, it hangs.
inline void rest(const D3 *x, const Q4<double> *q, const double *length, const double *EI, const double *GJ, const D3 *weight, int n, double hold, double limit,
                 D3 *curled) {
  D3 T{0, 0, 0}, M{0, 0, 0};
  for (int j = n - 1; j > 0; j--) {
    T = T + weight[j];
    M = M + cross(x[j] - x[j - 1], T); // at joint j - 1
    double la = j > 1 ? length[j - 1] : 0, span = .5 * (la + length[j]);
    double ei = j > 1 ? .5 * (EI[j - 1] + EI[j]) : EI[j], gj = j > 1 ? .5 * (GJ[j - 1] + GJ[j]) : GJ[j];
    D3 k = curl(q[j - 1], q[j]), t = k * .5, m = back(frame(q[j - 1]), M);
    // J^T K (k - k0) / span = m
    M3<double> JT = {{1 + t.x * t.x, t.x * t.y - t.z, t.y + t.x * t.z}, {t.z + t.x * t.y, 1 + t.y * t.y, t.y * t.z - t.x}, {t.x * t.z - t.y, t.x + t.y * t.z, 1 + t.z * t.z}};
    D3 a = JT.a, b = JT.b, c = JT.c;
    double det = dot(a, cross(b, c));
    D3 s = (cross(b, c) * m.x + cross(c, a) * m.y + cross(a, b) * m.z) * (1 / det);
    D3 by = D3{s.x / ei, s.y / ei, s.z / gj} * (span * hold);
    double size = std::sqrt(dot(by, by)), most = limit * span;
    curled[j - 1] = k - by * (size > most ? most / size : 1);
  }
  curled[n - 1] = {0, 0, 0};
}
} // namespace hair
