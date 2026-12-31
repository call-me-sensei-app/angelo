// SPDX-License-Identifier: MIT OR Apache-2.0
// What happens in a step, stage by stage. One text for the processor, CUDA and Metal, as strand.h.
// Hairs lie in blocks of `lanes`, sorted by length. Element c of row i of a hair in an array of C numbers a row:
// p[((off[block] + i) * C + c) * lanes + lane].
#pragma once
#include "strand.h"

namespace hair {
typedef V3<float> F3;
typedef Q4<float> FQ;

enum { TOUCH = 10 }; // numbers a touch place: direction 3, where its plane is, room left, distance kept, way of the skin in this step 3, how far `near` goes
enum { NEAR = 12 };  // triangles that it remembers
enum { ROUNDS = 24 }; // at most in a step
enum { SUMS = 6 };
enum { CELL = 8 };  // numbers a cell: push 3, mean speed 3, share of room, hold

struct World {
  int hairs, blocks, rows, lanes, touches;
  // Of a block: its first row. Of a hair: how many rows.
  const THERE int *off;
  const THERE int *count;
  THERE float *countf;
  // Rows that stay as they are.
  THERE float *length, *weight, *mass, *bend, *rest, *stay, *home; // weight: of the segment, mass: of the point, kg
  const THERE int *touch, *touchN; // first touch place of the segment, how many
  const THERE int *of;       // of a touch place: hair and row
  const THERE int *spots;    // how many volume places it has
  THERE float *room;         // of a segment: how much hair all fibres it stands for hold in each volume place, over a cell's room
  THERE float *usual;        // of a segment: share of room it is used to
  // Rows that move.
  THERE float *x, *old, *v, *q, *spin, *pull, *was, *target, *force, *firm, *work, *field, *breeze, *slow, *slope; // breeze: wind of its own at each point, m/s
  // Hairs.
  const THERE float *root0, *root1, *turn0, *turn1; // 3, 4: the skin at the start and the end of the call; interleaved like one row
  const THERE float *skin;   // 4: frame at the root as drawn
  THERE float *place;        // TOUCH a touch place
  THERE float *near;         // NEAR a touch place: numbers of triangles, as floats like all that a saved state holds
  // Volume.
  THERE int *sum;            // SUMS a cell: room, room times usual, room times speed 3
  THERE float *cell;         // CELL a cell
  int nx, ny, nz;
  F3 low;
  float dx, common;          // what `usual` is on average: the sums count in it, or small numbers would be lost
  // Bodies.
  const THERE float *body0, *body1; // 3 a point
  const THERE int *tri;             // 3
  const THERE int *rim;             // bit k: nothing goes on past the side across from corner k; 8: its piece is open
  const THERE int *binFirst, *binTri;
  int bx, by, bz, bodies;
  F3 blow;
  float bdx;
  // This step.
  THERE int *tally;                // rounds, hairs left unsolved, points inside a body
  float enough, lost;               // m: a round that moves nothing further is the last; a hair that still goes further then isn't solved
  float h, at0, at1;               // seconds; shares of the call gone before and after it
  F3 middle; M3<float> facing;     // rows: from the world to the frame that goes with the skin, y = facing (x - middle)
  F3 middle0; M3<float> facing0;   // a step ago
  F3 gravity, wind;
  float loss, air, cling, rub, grips, gap, fast, solid, crawl;
  // Of the fibre: s; drag over mass, 1/s; m/s2; friction on hair and on bodies; m; Young over density, m2/s2; kg/m3.
  // crawl: how far bodies move against the skin's frame in a step, m
};

HAIR_FN int place(const THERE World &w, int hair, int row) { return (w.off[hair / w.lanes] + row) * w.lanes + hair % w.lanes; }
HAIR_FN F3 get(const THERE float *p, const THERE World &w, int hair, int row) {
  int r = w.off[hair / w.lanes] + row, l = hair % w.lanes;
  return {p[(r * 3) * w.lanes + l], p[(r * 3 + 1) * w.lanes + l], p[(r * 3 + 2) * w.lanes + l]};
}
HAIR_FN void put(THERE float *p, const THERE World &w, int hair, int row, F3 v) {
  int r = w.off[hair / w.lanes] + row, l = hair % w.lanes;
  p[(r * 3) * w.lanes + l] = v.x, p[(r * 3 + 1) * w.lanes + l] = v.y, p[(r * 3 + 2) * w.lanes + l] = v.z;
}
HAIR_FN void putAll(const THERE World &w, int hair, int row, int l, F3 f, S3<float> K) {
  put(w.force, w, hair, row, f);
  THERE float *p = w.firm + (w.off[hair / w.lanes] + row) * 6 * w.lanes + l;
  p[0] = K.xx, p[w.lanes] = K.xy, p[2 * w.lanes] = K.xz, p[3 * w.lanes] = K.yy, p[4 * w.lanes] = K.yz, p[5 * w.lanes] = K.zz;
}
HAIR_FN F3 local(const THERE World &w, F3 x) { return w.facing * (x - w.middle); }

// One hair, or a bundle of them, in the arrays.
template <class T> struct Moves {
  Strand<T> s;
  Rows<T> old, v, spin, stay, home, field, slow, slope;
  Rows<T> root0, root1, turn0, turn1, skin;
};
template <class T> HAIR_FN Moves<T> moves(const THERE World &w, int block, int lane, int stride) {
  int r = w.off[block], l = w.lanes;
  Moves<T> m;
#define ROWS(name, C) Rows<T>{(THERE T *)(w.name + r * C * l + lane), stride}
#define HEAD(name, C) Rows<T>{(THERE T *)(w.name + block * C * l + lane), stride}
  m.s.rows = w.off[block + 1] - r;
  m.s.count = HEAD(countf, 1).one(0);
  m.s.length = ROWS(length, 1), m.s.mass = ROWS(mass, 1), m.s.bend = ROWS(bend, 2), m.s.rest = ROWS(rest, 3);
  m.s.x = ROWS(x, 3), m.s.q = ROWS(q, 4), m.s.pull = ROWS(pull, 3), m.s.target = ROWS(target, 3);
  m.s.force = ROWS(force, 3), m.s.firm = ROWS(firm, 6), m.s.was = ROWS(was, 3), m.s.work = ROWS(work, WORK);
  m.old = ROWS(old, 3), m.v = ROWS(v, 3), m.spin = ROWS(spin, 4), m.stay = ROWS(stay, 1), m.home = ROWS(home, 3);
  m.field = ROWS(field, 3), m.slow = ROWS(slow, 1), m.slope = ROWS(slope, 3);
  m.root0 = HEAD(root0, 3), m.root1 = HEAD(root1, 3), m.turn0 = HEAD(turn0, 4), m.turn1 = HEAD(turn1, 4), m.skin = HEAD(skin, 4);
#undef ROWS
#undef HEAD
  return m;
}

// The step begins: the root goes with the skin, the hair on as it turned in the last step. That is where the forces are looked up.
template <class T> HAIR_FN void begin(const THERE World &w, HERE const Moves<T> &m) {
  const T one = T{} + 1, a = T{} + (1 - w.at1), b = T{} + w.at1, h = T{} + w.h;
  Q4<T> t0 = m.turn0.q4(0), t1 = m.turn1.q4(0);
  T side = pick(t0.x * t1.x + t0.y * t1.y + t0.z * t1.z + t0.w * t1.w < 0, -one, one) * b;
  Q4<T> t = unit(Q4<T>{t0.x * a + t1.x * side, t0.y * a + t1.y * side, t0.z * a + t1.z * side, t0.w * a + t1.w * side});
  M3<T> to = frame(t);
  V3<T> x = m.root0.v3(0) * a + m.root1.v3(0) * b, base = x;
  V3<T> fall = {T{} + w.gravity.x, T{} + w.gravity.y, T{} + w.gravity.z};
  Q4<T> last = m.s.q.q4(0), now = t * m.skin.q4(0);
  m.old.v3(0, m.s.x.v3(0)), m.s.x.v3(0, x), m.s.q.q4(0, now);
  for (int i = 1; i < m.s.rows; i++) {
    Q4<T> q = m.s.q.q4(i);
    m.s.was.v3(i - 1, curl(last, q));
    last = q;
    V3<T> was = m.s.x.v3(i);
    m.old.v3(i, was);
    m.s.target.v3(i, was + m.v.v3(i) * h + (fall + m.field.v3(i)) * (h * h));
    T held = m.stay.one(i) * m.s.mass.one(i); // drawn after the groom by a spring
    m.slope.v3(i, (base + to * m.home.v3(i) - was) * held), m.slow.one(i, held * h);
    q = unit(m.spin.q4(i) * q);
    m.spin.q4(i, last); // the frame a step ago, until the end of this one
    m.s.q.q4(i, q);
    x = x + along(q) * m.s.length.one(i);
    m.s.x.v3(i, x);
  }
}
// far: what the last round moved. A hair that found no balance keeps the shape that it had a step ago and goes with its root.
template <class T> HAIR_FN void finish(const THERE World &w, HERE const Moves<T> &m, T far) {
  const T per = T{} + 1 / w.h, lost = T{} + w.lost, none = T{};
  V3<T> x = m.s.x.v3(0);
  for (int i = 1; i < m.s.rows; i++) {
    Q4<T> q = m.s.q.q4(i), was = m.spin.q4(i);
    q = {pick(far < lost, q.x, was.x), pick(far < lost, q.y, was.y), pick(far < lost, q.z, was.z), pick(far < lost, q.w, was.w)};
    V3<T> f = m.s.pull.v3(i);
    m.s.pull.v3(i, {pick(far < lost, f.x, none), pick(far < lost, f.y, none), pick(far < lost, f.z, none)});
    x = x + along(q) * m.s.length.one(i);
    m.s.q.q4(i, q), m.s.x.v3(i, x);
  }
  m.v.v3(0, (m.s.x.v3(0) - m.old.v3(0)) * per);
  for (int i = 1; i < m.s.rows; i++) {
    m.v.v3(i, (m.s.x.v3(i) - m.old.v3(i)) * per);
    m.spin.q4(i, unit(m.s.q.q4(i) * conj(m.spin.q4(i))));
  }
}

// Volume. Each segment lays its places into the eight cells around them.
HAIR_FN bool eight(const THERE World &w, F3 x, HERE int *c, HERE float *f) {
  F3 y = (local(w, x) - w.low) * (1 / w.dx);
  if (!(y.x >= 1 && y.y >= 1 && y.z >= 1 && y.x < w.nx - 2 && y.y < w.ny - 2 && y.z < w.nz - 2)) return false;
  int i = (int)y.x, j = (int)y.y, k = (int)y.z;
  *c = i + w.nx * (j + w.ny * k);
  f[0] = y.x - i, f[1] = y.y - j, f[2] = y.z - k;
  return true;
}
HAIR_FN float share(HERE const float *f, int e) { return (e & 1 ? f[0] : 1 - f[0]) * (e & 2 ? f[1] : 1 - f[1]) * (e & 4 ? f[2] : 1 - f[2]); }
HAIR_FN int corner(const THERE World &w, int e) { return (e & 1) + w.nx * ((e >> 1 & 1) + w.ny * (e >> 2 & 1)); }

// ADD2 adds to two neighbours, on a card as one number of 64 bits: then the second has lent one wherever the first is below zero.
#ifdef PAIRS
HAIR_FN int second(const THERE int *s) { return s[1] + (s[0] < 0); }
#else
HAIR_FN int second(const THERE int *s) { return s[1]; }
#endif
HAIR_FN int whole(float a) { return (int)(a < 0 ? a - .5f : a + .5f); }
#define ROOM 16777216.f
#define SPEED 262144.f
// Units of the sums: the share of room up to 128, times m/s up to 8192

HAIR_FN void lay(const THERE World &w, int hair) {
  int n = w.count[hair];
  F3 a = get(w.x, w, hair, 0), va = get(w.v, w, hair, 0);
  for (int j = 1; j < n; j++) {
    F3 b = get(w.x, w, hair, j), vb = get(w.v, w, hair, j);
    int p = place(w, hair, j), many = w.spots[p];
    float room = w.room[p], usual = w.usual[p] / w.common;
    for (int k = 0; k < many; k++) {
      float t = (k + .5f) / many, f[3];
      int c;
      if (!eight(w, a * (1 - t) + b * t, &c, f)) continue;
      F3 v = va * (1 - t) + vb * t;
      for (int e = 0; e < 8; e++) {
        float r = room * share(f, e);
        THERE int *s = w.sum + SUMS * (c + corner(w, e));
        ADD2(s, whole(r * ROOM), whole(r * usual * ROOM)), ADD2(s + 2, whole(r * v.x * SPEED), whole(r * v.y * SPEED)), ADD(s + 4, whole(r * v.z * SPEED));
      }
    }
    a = b, va = vb;
  }
}

// The sums of a cell and its 26 neighbours, 1 2 1 each way: room, speed, usual.
HAIR_FN void soft(const THERE World &w, int i, int j, int k, HERE float *out) {
  for (int c = 0; c < 5; c++) out[c] = 0; // room, its speed 3, usual
  for (int e = 0; e < 27; e++) {
    int a = e % 3 - 1, b = e / 3 % 3 - 1, d = e / 9 - 1;
    if (i + a < 0 || j + b < 0 || k + d < 0 || i + a >= w.nx || j + b >= w.ny || k + d >= w.nz) continue;
    float f = (a ? .25f : .5f) * (b ? .25f : .5f) * (d ? .25f : .5f);
    const THERE int *s = w.sum + SUMS * (i + a + w.nx * (j + b + w.ny * (k + d)));
    out[0] += f * s[0] * (1 / ROOM), out[4] += f * second(s) * (1 / ROOM) * w.common;
    out[1] += f * s[2] * (1 / SPEED), out[2] += f * second(s + 2) * (1 / SPEED), out[3] += f * s[4] * (1 / SPEED);
  }
}
// How hard hair of the share `phi` of the room presses where it is used to `usual`: over density, m2/s2. Van Wyk's law for masses of fibres,
// but no pressure runs faster than half a cell a step.
HAIR_FN float press(const THERE World &w, float phi, float usual) {
  if (phi <= usual) return 0;
  float c = 3 * .01f * w.fast * phi * phi; // w.fast: Young over density
  float top = .5f * w.dx / w.h;
  return least(c, top * top) * (phi / usual - 1);
}
HAIR_FN void settle(const THERE World &w, int c) { // first pass: share, mean speed and pressure of a cell
  float o[5];
  soft(w, c % w.nx, c / w.nx % w.ny, c / w.nx / w.ny, o);
  THERE float *q = w.cell + CELL * c;
  float per = 1 / most(o[0], 1e-9f);
  q[3] = o[1] * per, q[4] = o[2] * per, q[5] = o[3] * per, q[6] = o[0];
  q[7] = press(w, o[0], most(o[4] * per, .2f * w.common));
}
HAIR_FN void push(const THERE World &w, int c) { // second pass: the way it is pushed, in the world
  int i = c % w.nx, j = c / w.nx % w.ny, k = c / w.nx / w.ny;
  if (i < 1 || j < 1 || k < 1 || i > w.nx - 2 || j > w.ny - 2 || k > w.nz - 2) return;
  THERE float *q = w.cell + CELL * c;
  F3 g;
  g.x = (q[7 + CELL] - q[7 - CELL]), g.y = (q[7 + CELL * w.nx] - q[7 - CELL * w.nx]), g.z = (q[7 + CELL * w.nx * w.ny] - q[7 - CELL * w.nx * w.ny]);
  g = back(w.facing, g) * (-.5f / w.dx);
  q[0] = g.x, q[1] = g.y, q[2] = g.z;
}

// Nearest place of a triangle, as shares of its corners.
HAIR_FN F3 nearest(F3 p, F3 a, F3 b, F3 c) {
  F3 ab = b - a, ac = c - a, ap = p - a;
  float d1 = dot(ab, ap), d2 = dot(ac, ap);
  if (d1 <= 0 && d2 <= 0) return {1, 0, 0};
  F3 bp = p - b;
  float d3 = dot(ab, bp), d4 = dot(ac, bp);
  if (d3 >= 0 && d4 <= d3) return {0, 1, 0};
  float vc = d1 * d4 - d3 * d2;
  if (vc <= 0 && d1 >= 0 && d3 <= 0) { float t = d1 / (d1 - d3); return {1 - t, t, 0}; }
  F3 cp = p - c;
  float d5 = dot(ab, cp), d6 = dot(ac, cp);
  if (d6 >= 0 && d5 <= d6) return {0, 0, 1};
  float vb = d5 * d2 - d1 * d6;
  if (vb <= 0 && d2 >= 0 && d6 <= 0) { float t = d2 / (d2 - d6); return {1 - t, 0, t}; }
  float va = d3 * d6 - d5 * d4;
  if (va <= 0 && d4 - d3 >= 0 && d5 - d6 >= 0) { float t = (d4 - d3) / ((d4 - d3) + (d5 - d6)); return {0, 1 - t, t}; }
  float s = 1 / (va + vb + vc);
  return {va * s, vb * s, vc * s};
}
HAIR_FN F3 lerp3(const THERE float *a, const THERE float *b, int i, float t) {
  return F3{a[3 * i], a[3 * i + 1], a[3 * i + 2]} * (1 - t) + F3{b[3 * i], b[3 * i + 1], b[3 * i + 2]} * t;
}

struct Skin { float far; F3 out, on, way; }; // signed distance, direction away from the body, nearest place, its way in this step
// The nearest of some triangles so far. At an edge or a corner several are as near: the one that is looked at most squarely says which side it is.
struct Best { int found; float d2, square, side; F3 at, normal, on; };
// was: where the place x was a step ago.
HAIR_FN float look(const THERE World &w, F3 x, F3 was, int t, HERE Best &q) {
  F3 p[3];
  for (int k = 0; k < 3; k++) p[k] = lerp3(w.body0, w.body1, w.tri[3 * t + k], w.at1);
  F3 b = nearest(x, p[0], p[1], p[2]), on = p[0] * b.x + p[1] * b.y + p[2] * b.z, d = x - on;
  float d2 = dot(d, d);
  if (d2 > q.d2 * 1.0001f + 1e-14f) return d2;
  F3 n = cross(p[1] - p[0], p[2] - p[0]);
  n = n * (1 / root(dot(n, n) + 1e-30f));
  // Past the rim of an open piece there is no inside. And what was well under it a step ago came round the rim: it meets the other face.
  int rim = w.rim[t];
  bool past = ((rim & 1) && b.x <= 0) || ((rim & 2) && b.y <= 0) || ((rim & 4) && b.z <= 0);
  if ((rim & 8) && !past && d2 > 9 * w.gap * w.gap) {
    for (int k = 0; k < 3; k++) p[k] = lerp3(w.body0, w.body1, w.tri[3 * t + k], w.at0);
    F3 m = cross(p[1] - p[0], p[2] - p[0]);
    past = dot(was - (p[0] * b.x + p[1] * b.y + p[2] * b.z), m) < -3 * w.gap * root(dot(m, m));
  }
  float up = dot(d, n), steep = up * up;
  if (past && up < 0) up = -up, n = n * -1.f;
  if (d2 < q.d2 * .9999f - 1e-14f || steep > q.square) q.found = t, q.at = b, q.normal = n, q.on = on, q.square = steep, q.side = up < 0 ? -1.f : 1.f;
  q.d2 = least(q.d2, d2);
  return d2;
}
HAIR_FN Best none(float reach) { Best q; q.found = -1, q.d2 = reach * reach, q.square = 0, q.side = 1, q.at = q.normal = q.on = F3{0, 0, 0}; return q; }
HAIR_FN bool told(const THERE World &w, F3 x, HERE const Best &q, HERE Skin &s) {
  if (q.found < 0) return false;
  F3 d = x - q.on;
  float len = root(dot(d, d));
  s.out = len > 1e-6f ? d * (q.side / len) : q.normal;
  s.far = q.side * len, s.on = q.on;
  s.way = {0, 0, 0};
  for (int k = 0; k < 3; k++) {
    int v = w.tri[3 * q.found + k];
    float b = k == 0 ? q.at.x : k == 1 ? q.at.y : q.at.z;
    s.way = s.way + (lerp3(w.body0, w.body1, v, w.at1) - lerp3(w.body0, w.body1, v, w.at0)) * b;
  }
  return true;
}
// Among all triangles, within the width of a bin. `near`: the nearest ones, to be looked at alone until the place has gone further than `left`.
HAIR_FN bool skin(const THERE World &w, F3 x, F3 was, HERE Skin &s, THERE float *near, HERE float *left) {
  F3 y = (local(w, x) - w.blow) * (1 / w.bdx);
  if (!w.bodies || !(y.x >= 0 && y.y >= 0 && y.z >= 0 && y.x < w.bx && y.y < w.by && y.z < w.bz)) return false;
  int c = (int)y.x + w.bx * ((int)y.y + w.by * (int)y.z), n = 0;
  Best q = none(w.bdx);
  float d[NEAR + 1];
  int who[NEAR + 1];
  for (int i = w.binFirst[c]; i < w.binFirst[c + 1]; i++) {
    int t = w.binTri[i];
    float d2 = look(w, x, was, t, q);
    if (!near || d2 >= w.bdx * w.bdx || (n > NEAR && d2 >= d[NEAR])) continue;
    int k = n > NEAR ? NEAR : n++;
    for (; k > 0 && d[k - 1] > d2; k--) d[k] = d[k - 1], who[k] = who[k - 1];
    d[k] = d2, who[k] = t;
  }
  if (near) {
    for (int k = 0; k < NEAR; k++) near[k] = k < n ? (float)who[k] : -1.f;
    // One that isn't among them is as far as the first left out, or a bin away.
    *left = q.found < 0 ? 0 : .49f * ((n > NEAR ? root(d[NEAR]) : w.bdx) - root(q.d2));
  }
  return told(w, x, q, s);
}
HAIR_FN bool skinOf(const THERE World &w, F3 x, F3 was, HERE Skin &s, const THERE float *near) {
  Best q = none(w.bdx);
  for (int k = 0; k < NEAR && near[k] >= 0; k++) look(w, x, was, (int)near[k], q);
  return told(w, x, q, s);
}

// Where a body is in this step for a touch place of a hair, at its place after `begin`: a plane.
HAIR_FN void touch(const THERE World &w, int i) {
  int hair = w.of[2 * i], j = w.of[2 * i + 1], p = place(w, hair, j);
  float t = (i - w.touch[p] + 1.f) / w.touchN[p];
  F3 x = get(w.x, w, hair, j - 1) * (1 - t) + get(w.x, w, hair, j) * t, o = get(w.old, w, hair, j - 1) * (1 - t) + get(w.old, w, hair, j) * t;
  F3 went = w.facing * (x - w.middle) - w.facing0 * (o - w.middle0);
  THERE float *q = w.place + TOUCH * i, *near = w.near + NEAR * i;
  float far = root(dot(went, went)) + w.crawl, left = q[9] - far;
  q[4] -= far;
  if (q[4] > 0) { q[3] = -1e30f, q[9] = left; return; }
  Skin s;
  bool there = left > 0 ? skinOf(w, x, o, s, near) : skin(w, x, o, s, near, &left);
  q[9] = left;
  if (!there) { q[4] = w.bdx - 3 * w.gap, q[3] = -1e30f; return; }
  q[4] = s.far - 3 * w.gap;
  q[0] = s.out.x, q[1] = s.out.y, q[2] = s.out.z, q[3] = dot(s.out, s.on), q[6] = s.way.x, q[7] = s.way.y, q[8] = s.way.z;
}

// What the hair meets there of other hairs and air: a slope and a resistance at each point.
HAIR_FN void meet(const THERE World &w, int hair) {
  int n = w.count[hair];
  F3 a = get(w.x, w, hair, 0), va = get(w.v, w, hair, 0), wa = w.wind + get(w.breeze, w, hair, 0);
  F3 fa = {0, 0, 0};
  float ka = 0;
  for (int j = 1; j < n; j++) {
    F3 b = get(w.x, w, hair, j), vb = get(w.v, w, hair, j), wb = w.wind + get(w.breeze, w, hair, j), fb = {0, 0, 0};
    float kb = 0;
    int p = place(w, hair, j), many = w.spots[p];
    float m = w.weight[p] / many;
    for (int k = 0; k < many; k++) {
      float t = (k + .5f) / many, f[3];
      F3 x = a * (1 - t) + b * t, v = va * (1 - t) + vb * t, go = {0, 0, 0}, mean = v;
      float phi = 0, over = 0;
      int c;
      if (eight(w, x, &c, f)) {
        mean = {0, 0, 0};
        for (int e = 0; e < 8; e++) {
          const THERE float *q = w.cell + CELL * (c + corner(w, e));
          float s = share(f, e);
          go = go + F3{q[0], q[1], q[2]} * s, mean = mean + F3{q[3], q[4], q[5]} * s, phi += q[6] * s, over += q[7] * s;
        }
      }
      // Air: what the hair drags along against what comes from outside.
      F3 wind = wa * (1 - t) + wb * t, d = wind - mean;
      float held = w.air * phi * w.solid, fresh = 1.2f * (root(dot(d, d)) + .05f) / .02f;
      F3 u = (mean * held + wind * fresh) * (1 / (held + fresh));
      // Rubbing of hair on hair: no more than its share of the pressure.
      F3 r = v - mean;
      float rub = w.rub * (over / w.dx + w.cling * least(phi / .01f, 1.f)) / (root(dot(r, r)) + .01f);
      float D = w.air + rub;
      F3 g = (go + u * w.air + mean * rub) * m;
      fa = fa + g * (1 - t), fb = fb + g * t, ka += m * D * (1 - t), kb += m * D * t;
    }
    if (j > 1) put(w.slope, w, hair, j - 1, get(w.slope, w, hair, j - 1) + fa), w.slow[place(w, hair, j - 1)] += ka;
    a = b, va = vb, wa = wb, fa = fb, ka = kb;
  }
  put(w.slope, w, hair, n - 1, get(w.slope, w, hair, n - 1) + fa), w.slow[place(w, hair, n - 1)] += ka;
}

// The forces of all that at x, before each sweep.
HAIR_FN void weigh(const THERE World &w, int hair) {
  int n = w.count[hair], l = hair % w.lanes;
  F3 a = get(w.x, w, hair, 0), oa = get(w.old, w, hair, 0), fa = {0, 0, 0};
  S3<float> Ka = same(0.f);
  const float per = 1 / (w.h * w.h), out_ = w.h * 1.f; // hair that starts inside comes out at 1 m/s
  for (int j = 1; j < n; j++) {
    F3 b = get(w.x, w, hair, j), ob = get(w.old, w, hair, j);
    int p = place(w, hair, j), first = w.touch[p], count = w.touchN[p];
    float slow = w.slow[p] / w.h;
    F3 fb = get(w.slope, w, hair, j) - (b - ob) * slow;
    S3<float> Kb = same(slow);
    float firm = 40 * w.weight[p] / most((float)count, 1.f) * per;
    for (int k = 0; k < count; k++) {
      const THERE float *q = w.place + TOUCH * (first + k);
      if (q[3] < -1e29f) continue;
      float t = (k + 1.f) / count;
      F3 out = {q[0], q[1], q[2]}, x = a * (1 - t) + b * t;
      F3 was = oa * (1 - t) + ob * t + F3{q[6], q[7], q[8]}, u = x - was; // u: its way over the body
      float deep = least(q[5], dot(out, was) - q[3] + out_) - (dot(out, x) - q[3]);
      if (deep <= 0) continue;
      float N = firm * deep, kn = firm;
      u = u - out * dot(out, u);
      float kt = least(firm, w.grips * N / (root(dot(u, u)) + 1e-9f));
      F3 f = out * N - u * kt;
      S3<float> K = same(kt) + outer(out, kn - kt);
      fa = fa + f * (1 - t), fb = fb + f * t, Ka = Ka + K * (1 - t), Kb = Kb + K * t;
    }
    if (j > 1) putAll(w, hair, j - 1, l, fa, Ka);
    a = b, oa = ob, fa = fb, Ka = Kb;
  }
  putAll(w, hair, n - 1, l, fa, Ka);
}
} // namespace hair
