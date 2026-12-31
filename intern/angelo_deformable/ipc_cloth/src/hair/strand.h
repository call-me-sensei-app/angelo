// SPDX-License-Identifier: MIT OR Apache-2.0
#pragma once
// One hair, one step: a rod of segments that keep their length, solved directly. See hair-new.md.
// The same text for the processor (T a bundle of hairs), CUDA and Metal (T float). No branch depends on a hair, so that a bundle
// goes through together; hairs shorter than their bundle carry empty segments at the tip.

#ifndef HAIR_FN
#define HAIR_FN inline
#define HERE
#define THERE
#endif

namespace hair {

template <class T> struct V3 {
  T x, y, z;
  HAIR_FN T &operator[](int c) { return c == 0 ? x : (c == 1 ? y : z); }
  HAIR_FN const T &operator[](int c) const { return c == 0 ? x : (c == 1 ? y : z); }
};
template <class T> struct Q4 {
  T x, y, z, w;
  HAIR_FN T &operator[](int c) { return c == 0 ? x : (c == 1 ? y : (c == 2 ? z : w)); }
  HAIR_FN const T &operator[](int c) const { return c == 0 ? x : (c == 1 ? y : (c == 2 ? z : w)); }
};
template <class T> struct S3 { T xx, xy, xz, yy, yz, zz; }; // symmetric
template <class T> struct M3 { V3<T> a, b, c; };            // rows

template <class T> HAIR_FN V3<T> operator+(V3<T> a, V3<T> b) { return {a.x + b.x, a.y + b.y, a.z + b.z}; }
template <class T> HAIR_FN V3<T> operator-(V3<T> a, V3<T> b) { return {a.x - b.x, a.y - b.y, a.z - b.z}; }
template <class T> HAIR_FN V3<T> operator*(V3<T> a, T s) { return {a.x * s, a.y * s, a.z * s}; }
template <class T> HAIR_FN T dot(V3<T> a, V3<T> b) { return a.x * b.x + a.y * b.y + a.z * b.z; }
template <class T> HAIR_FN V3<T> cross(V3<T> a, V3<T> b) { return {a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x}; }

template <class T> HAIR_FN S3<T> operator+(S3<T> a, S3<T> b) { return {a.xx + b.xx, a.xy + b.xy, a.xz + b.xz, a.yy + b.yy, a.yz + b.yz, a.zz + b.zz}; }
template <class T> HAIR_FN S3<T> operator-(S3<T> a, S3<T> b) { return {a.xx - b.xx, a.xy - b.xy, a.xz - b.xz, a.yy - b.yy, a.yz - b.yz, a.zz - b.zz}; }
template <class T> HAIR_FN S3<T> operator*(S3<T> a, T s) { return {a.xx * s, a.xy * s, a.xz * s, a.yy * s, a.yz * s, a.zz * s}; }
template <class T> HAIR_FN V3<T> operator*(S3<T> m, V3<T> v) {
  return {m.xx * v.x + m.xy * v.y + m.xz * v.z, m.xy * v.x + m.yy * v.y + m.yz * v.z, m.xz * v.x + m.yz * v.y + m.zz * v.z};
}
template <class T> HAIR_FN S3<T> same(T s) { return {s, T{}, T{}, s, T{}, s}; } // s times one
template <class T> HAIR_FN S3<T> outer(V3<T> a, T s) { return {a.x * a.x * s, a.x * a.y * s, a.x * a.z * s, a.y * a.y * s, a.y * a.z * s, a.z * a.z * s}; }
template <class T> HAIR_FN S3<T> inverse(S3<T> m) {
  T a = m.yy * m.zz - m.yz * m.yz, b = m.xz * m.yz - m.xy * m.zz, c = m.xy * m.yz - m.xz * m.yy;
  T d = T{} + 1 / (m.xx * a + m.xy * b + m.xz * c);
  return {a * d, b * d, c * d, (m.xx * m.zz - m.xz * m.xz) * d, (m.xy * m.xz - m.xx * m.yz) * d, (m.xx * m.yy - m.xy * m.xy) * d};
}

template <class T> HAIR_FN V3<T> operator*(M3<T> m, V3<T> v) { return {dot(m.a, v), dot(m.b, v), dot(m.c, v)}; }
template <class T> HAIR_FN V3<T> back(M3<T> m, V3<T> v) { return m.a * v.x + m.b * v.y + m.c * v.z; } // transposed
template <class T> HAIR_FN M3<T> operator+(M3<T> a, M3<T> b) { return {a.a + b.a, a.b + b.b, a.c + b.c}; }
template <class T> HAIR_FN M3<T> operator*(S3<T> s, M3<T> m) {
  return {m.a * s.xx + m.b * s.xy + m.c * s.xz, m.a * s.xy + m.b * s.yy + m.c * s.yz, m.a * s.xz + m.b * s.yz + m.c * s.zz};
}
template <class T> HAIR_FN M3<T> operator*(M3<T> m, S3<T> s) { return {s * m.a, s * m.b, s * m.c}; }
// A s A^T
template <class T> HAIR_FN S3<T> around(M3<T> A, S3<T> s) {
  V3<T> a = s * A.a, b = s * A.b, c = s * A.c;
  return {dot(A.a, a), dot(A.a, b), dot(A.a, c), dot(A.b, b), dot(A.b, c), dot(A.c, c)};
}
template <class T> HAIR_FN M3<T> flip(M3<T> m) { return {{m.a.x, m.b.x, m.c.x}, {m.a.y, m.b.y, m.c.y}, {m.a.z, m.b.z, m.c.z}}; }
// The symmetric part of A B, which is symmetric but for rounding.
template <class T> HAIR_FN S3<T> even(M3<T> A, M3<T> B) {
  M3<T> t = flip(B);
  return {dot(A.a, t.a), (dot(A.a, t.b) + dot(A.b, t.a)) * T(.5f + T{}), (dot(A.a, t.c) + dot(A.c, t.a)) * T(.5f + T{}),
          dot(A.b, t.b), (dot(A.b, t.c) + dot(A.c, t.b)) * T(.5f + T{}), dot(A.c, t.c)};
}

template <class T> HAIR_FN Q4<T> operator*(Q4<T> a, Q4<T> b) {
  return {a.w * b.x + a.x * b.w + a.y * b.z - a.z * b.y, a.w * b.y - a.x * b.z + a.y * b.w + a.z * b.x,
          a.w * b.z + a.x * b.y - a.y * b.x + a.z * b.w, a.w * b.w - a.x * b.x - a.y * b.y - a.z * b.z};
}
template <class T> HAIR_FN Q4<T> conj(Q4<T> q) { return {-q.x, -q.y, -q.z, q.w}; }
template <class T> HAIR_FN Q4<T> unit(Q4<T> q) {
  T s = T{} + 1 / root(q.x * q.x + q.y * q.y + q.z * q.z + q.w * q.w);
  return {q.x * s, q.y * s, q.z * s, q.w * s};
}
template <class T> HAIR_FN Q4<T> turn(V3<T> t) { return unit(Q4<T>{t.x * (T{} + .5f), t.y * (T{} + .5f), t.z * (T{} + .5f), T{} + 1}); } // by t, to second order
template <class T> HAIR_FN V3<T> along(Q4<T> q) { // the third axis of a frame: where its segment points
  return {(q.x * q.z + q.w * q.y) * (T{} + 2), (q.y * q.z - q.w * q.x) * (T{} + 2), T{} + 1 - (q.x * q.x + q.y * q.y) * (T{} + 2)};
}
template <class T> HAIR_FN M3<T> frame(Q4<T> q) { // rows of the matrix from the frame into the world
  T two = T{} + 2, one = T{} + 1;
  return {{one - two * (q.y * q.y + q.z * q.z), two * (q.x * q.y - q.w * q.z), two * (q.x * q.z + q.w * q.y)},
          {two * (q.x * q.y + q.w * q.z), one - two * (q.x * q.x + q.z * q.z), two * (q.y * q.z - q.w * q.x)},
          {two * (q.x * q.z - q.w * q.y), two * (q.y * q.z + q.w * q.x), one - two * (q.x * q.x + q.y * q.y)}};
}
// Curvature of a joint times its length: 2 tan(half the turn) about its axis, seen from either frame.
template <class T> HAIR_FN V3<T> curl(Q4<T> a, Q4<T> b) {
  Q4<T> r = conj(a) * b;
  T s = (T{} + 2) / pick(r.w < 0, least(r.w, T{} - 1e-3f), most(r.w, T{} + 1e-3f));
  return {r.x * s, r.y * s, r.z * s};
}

// Rows of a hair, i = 0 at the root: element c of row i at p[(i * C + c) * stride].
template <class T> struct Rows {
  THERE T *p;
  int stride;
  HAIR_FN THERE T &at(int row, int width, int c) const { return p[(row * width + c) * stride]; }
  HAIR_FN T one(int i) const { return p[i * stride]; }
  HAIR_FN void one(int i, T v) const { p[i * stride] = v; }
  HAIR_FN V3<T> v3(int i, int width = 3, int c = 0) const { return {at(i, width, c), at(i, width, c + 1), at(i, width, c + 2)}; }
  HAIR_FN void v3(int i, V3<T> v, int width = 3, int c = 0) const { at(i, width, c) = v.x, at(i, width, c + 1) = v.y, at(i, width, c + 2) = v.z; }
  HAIR_FN Q4<T> q4(int i) const { return {at(i, 4, 0), at(i, 4, 1), at(i, 4, 2), at(i, 4, 3)}; }
  HAIR_FN void q4(int i, Q4<T> v) const { at(i, 4, 0) = v.x, at(i, 4, 1) = v.y, at(i, 4, 2) = v.z, at(i, 4, 3) = v.w; }
  HAIR_FN S3<T> s3(int i, int width = 6, int c = 0) const {
    return {at(i, width, c), at(i, width, c + 1), at(i, width, c + 2), at(i, width, c + 3), at(i, width, c + 4), at(i, width, c + 5)};
  }
  HAIR_FN void s3(int i, S3<T> v, int width = 6, int c = 0) const {
    at(i, width, c) = v.xx, at(i, width, c + 1) = v.xy, at(i, width, c + 2) = v.xz, at(i, width, c + 3) = v.yy, at(i, width, c + 4) = v.yz, at(i, width, c + 5) = v.zz;
  }
};

enum { WORK = 43 }; // numbers a row that a sweep keeps between tip and root, the last 3 until the next round

// All that a sweep reads and writes. Row i holds point i and the segment that ends there; row 0 the root and the frame of the skin.
template <class T> struct Strand {
  int rows;          // of the longest hair in the bundle
  T count;           // rows of each hair, as a number
  Rows<T> length;    // of the segment, m
  Rows<T> mass;      // of the point, kg, for one fibre
  Rows<T> bend;      // 2 a row: EI and GJ of the segment, N m2
  Rows<T> rest;      // 3 a row: curl at rest of the joint after row i
  Rows<T> x, q, pull; // 3, 4 and 3: place, frame, force in the segment
  Rows<T> target;    // 3: where the point would go if nothing held it
  Rows<T> force;     // 3: of all that the hair meets, at x
  Rows<T> firm;      // 6: how much that grows against a move
  Rows<T> was;       // 3: curl of the joint a step ago
  Rows<T> work;      // WORK
};

// One round of Newton: the forces at x are given, the hair goes to where they balance to first order. Returns the largest move.
// h: seconds of the step. loss: seconds, viscosity over stiffness. part: how much of its step the hair took in the last round, 0 before the first.
template <class T> HAIR_FN T sweep(HERE const Strand<T> &s, T h, T loss, HERE T &part) {
  const T one = T{} + 1, none = T{}, half = T{} + .5f;
  const T per = one / (h * h), slow = loss / h;
  // From the tip to the root. The 6 x 6 block of segment j: [S B; B^T -Y], its inverse [P Q; Q^T -N].
  S3<T> Wnext = same(none), Hhere = same(none); // of point j, of joint j (after segment j)
  V3<T> Mhere = {none, none, none}, move = {none, none, none};
  S3<T> P = same(none), N = same(none);
  M3<T> Q = {move, move, move};
  V3<T> yT = move, yF = move;
  int last = s.rows - 1;
  {
    T there = pick(s.count > T{} + (float)last, one, none);
    S3<T> A = same(s.mass.one(last) * per) + s.firm.s3(last);
    Wnext = inverse(A * there + same(one - there)) * there;
    move = Wnext * ((s.target.v3(last) - s.x.v3(last)) * (s.mass.one(last) * per) + s.force.v3(last));
  }
  T alive = none; // whether segment j + 1 is there
  for (int j = last; j > 0; j--) {
    T here = pick(s.count > T{} + (float)j, one, none), before = pick(s.count > T{} + (float)(j - 1), one, none); // segment j; point j - 1, the tip may be there without the segment
    // Point j - 1; the root goes where the skin goes.
    S3<T> W = same(none);
    V3<T> r = {none, none, none};
    if (j > 1) {
      T m = s.mass.one(j - 1) * per;
      S3<T> A = same(m) + s.firm.s3(j - 1);
      W = inverse(A * before + same(one - before)) * before;
      r = W * ((s.target.v3(j - 1) - s.x.v3(j - 1)) * m + s.force.v3(j - 1));
    }
    // Joint j - 1 between the frames of j - 1 and j. The first one is clamped in the skin, half a segment away.
    Q4<T> qa = s.q.q4(j - 1), qb = s.q.q4(j);
    T lb = s.length.one(j), la = j > 1 ? s.length.one(j - 1) : none;
    T span = pick(here > none, (la + lb) * half, one);
    T ea = j > 1 ? s.bend.at(j - 1, 2, 0) : s.bend.at(j, 2, 0), eb = s.bend.at(j, 2, 0);
    T ga = j > 1 ? s.bend.at(j - 1, 2, 1) : s.bend.at(j, 2, 1), gb = s.bend.at(j, 2, 1);
    T EI = (ea + eb) * half / span * here, GJ = (ga + gb) * half / span * here;
    V3<T> k = curl(qa, qb), k0 = s.rest.v3(j - 1), k1 = s.was.v3(j - 1), t = k * half;
    V3<T> m = (k - k0) + (k - k1) * slow;
    m = {m.x * EI, m.y * EI, m.z * GJ};
    m = m + cross(t, m) + t * dot(t, m); // J^T m
    // J = 1 - [t] + t t^T, in the world. H = R J^T K J R^T
    M3<T> J = {{one + t.x * t.x, t.z + t.x * t.y, t.x * t.z - t.y}, {t.x * t.y - t.z, one + t.y * t.y, t.x + t.y * t.z}, {t.y + t.x * t.z, t.y * t.z - t.x, one + t.z * t.z}};
    M3<T> R = frame(qa), JT = flip(J);
    T firmer = one + slow;
    S3<T> K = {EI * firmer, none, none, EI * firmer, none, GJ * firmer};
    // To second order a turn u changes k by J u (1 + t.u / 2): that adds (t m^T + m t^T) / 2. Without it a joint bent by a right angle is taken
    // for half as stiff as it is, and the rounds jump to and fro for ever. Of its two parts the one that holds is kept.
    T tl = root(dot(t, t) + 1e-30f), ml = root(dot(m, m) + 1e-37f);
    S3<T> H = around(R, around(JT, K) + outer(t * ml + m * tl, here * .25f / (tl * ml)));
    V3<T> M = R * m;
    // The block.
    V3<T> e = along(qb) * lb;
    T tight = most(dot(s.pull.v3(j), along(qb)), none) * lb; // a pulled segment resists turning
    V3<T> d = along(qb);
    S3<T> Y = H + Hhere + (same(one) - outer(d, one)) * tight;
    S3<T> S = W + Wnext;
    M3<T> B = {{none, e.z, -e.y}, {-e.z, none, e.x}, {e.y, -e.x, none}}; // minus [e]
    V3<T> bT = move - r, bF = M - Mhere;
    // What the segments further out do to it.
    S3<T> Wo = Wnext * alive, Ho = Hhere;
    M3<T> WQ = Wo * Q;
    M3<T> Ws = {{Wo.xx, Wo.xy, Wo.xz}, {Wo.xy, Wo.yy, Wo.yz}, {Wo.xz, Wo.yz, Wo.zz}}, Hs = {{Ho.xx, Ho.xy, Ho.xz}, {Ho.xy, Ho.yy, Ho.yz}, {Ho.xz, Ho.yz, Ho.zz}};
    S = S - around(Ws, P);
    B = B + WQ * Ho;
    Y = Y - around(Hs, N);
    bT = bT + Wo * yT;
    bF = bF - Ho * yF;
    S = S * here + same(one - here);
    Y = Y * here + same(one - here);
    // Its inverse.
    S3<T> Si = inverse(S);
    M3<T> SB = Si * B;
    N = inverse(Y + even(flip(B), SB));
    Q = SB * N;
    P = Si - even(Q, flip(SB));
    yT = (P * bT + Q * bF) * here;
    yF = (back(Q, bT) - N * bF) * here;
    s.work.s3(j, P, WORK, 0), s.work.s3(j, N, WORK, 6), s.work.v3(j, Q.a, WORK, 12), s.work.v3(j, Q.b, WORK, 15), s.work.v3(j, Q.c, WORK, 18);
    s.work.v3(j, yT, WORK, 21), s.work.v3(j, yF, WORK, 24);
    s.work.s3(j, Wnext, WORK, 27), s.work.s3(j, Hhere, WORK, 33); // of point j and joint j, that is between j and j + 1
    s.work.at(j, WORK, 39) = here;
    Wnext = W, Hhere = H, Mhere = M, move = r, alive = here;
  }
  // From the root to the tip.
  V3<T> uT = {none, none, none}, uF = uT;
  S3<T> Wo = same(none), Ho = same(none);
  T far = none, all = none, turned = none, change = none;
  for (int j = 1; j <= last; j++) {
    S3<T> P = s.work.s3(j, WORK, 0), N = s.work.s3(j, WORK, 6);
    M3<T> Q = {s.work.v3(j, WORK, 12), s.work.v3(j, WORK, 15), s.work.v3(j, WORK, 18)};
    T here = s.work.at(j, WORK, 39);
    V3<T> a = Wo * uT, b = Ho * uF; // the row above, O = [-W 0; 0 H]
    V3<T> T_ = s.work.v3(j, WORK, 21) + (P * a - Q * b) * here, F = s.work.v3(j, WORK, 24) + (back(Q, a) + N * b) * here;
    s.pull.v3(j, T_);
    // No segment turns by more than a radian in a round.
    T big = root(dot(F, F) + 1e-30f);
    V3<T> f = F * least(one, one / big), f0 = s.work.v3(j, WORK, 40), d = f - f0;
    turned = turned - dot(f0, d) * here, change = change + dot(d, d) * here;
    s.work.v3(j, f, WORK, 40);
    uT = T_, uF = f, Wo = s.work.s3(j, WORK, 27), Ho = s.work.s3(j, WORK, 33);
  }
  // The stiffness leaves out how turns of neighbours work on each other: a hair that is bent and twisted far would jump to and fro for ever.
  // How the step changed since the last round says how much of it to take (Aitken).
  part = pick(part > none, least(one, most(part * turned / (change + 1e-30f), T{} + .1f)), one);
  V3<T> x = s.x.v3(0);
  for (int j = 1; j <= last; j++) {
    T here = s.work.at(j, WORK, 39);
    Q4<T> q = unit(turn(s.work.v3(j, WORK, 40) * part) * s.q.q4(j));
    s.q.q4(j, q);
    x = x + along(q) * s.length.one(j);
    V3<T> gone = x - s.x.v3(j);
    T way = dot(gone, gone) * here;
    far = most(far, way), all = all + way;
    s.x.v3(j, x);
  }
  return pick(all < 1e30f, root(far), T{} + 1e15f); // the larger of two numbers forgets one that is none, their sum doesn't
}

} // namespace hair
