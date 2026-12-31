// SPDX-License-Identifier: MIT OR Apache-2.0
// One implicit step as a minimisation, by Newton's method.
//
//   E(x) = |x - y|²M/2h² + stretch + bending + contact + friction
//
// after Li et al. 2020 (Incremental Potential Contact). Stretch and shear per
// triangle after Baraff and Witkin 1998.
#include "inside.h"
#include "bend.h"
#include "near.h"
#include "schwarz.h"
#include "shell.h"
#include "tangle.h"
#ifdef CARD
#ifdef __APPLE__
#include "card/apple.h"
#else
#include "card/cuda.h"
#endif
#include "card/layout.h"
#endif
#include <bit>
#include <chrono>
#include <climits>
#include <cstdio>
#include <cstring>
#include <map>
#include <random>
#include <set>
#include <utility>
#include <stdexcept>

namespace cloth {
static double now() {
  return std::chrono::duration<double>(
             std::chrono::steady_clock::now().time_since_epoch())
      .count();
}

// Contact energy per area over pressure and reach, as a function of
// u = distance / reach. Zero with two derivatives at one, infinite at zero.
static double barrier(double u) { return -(u - 1) * (u - 1) * std::log(u); }
static double barrier1(double u) {
  return -2 * (u - 1) * std::log(u) - (u - 1) * (u - 1) / u;
}
static double barrier2(double u) {
  double a = (u - 1) / u;
  return -2 * std::log(u) - 4 * a + a * a;
}
// Landing. A contact pushes back like a spring, so cloth would bounce. While the
// gap closes it also brakes, about as hard as the damper that just stops the
// cloth's own weight on that spring without a rebound, 2 sqrt(barrier2). Close to
// that is 1/u + 2 - 3u, and then the brake has an exact energy: its integral over
// the way from the gap at the start of the step, `from`, on.
static double brake(double u, double from) {
  return u < from ? from * std::log(from / u) + (2 * from - 1) * (from - u) -
                        (1 + 1.5 * from) * (from * from - u * u) + from * from * from - u * u * u
                  : 0;
}
static double brake1(double u, double from) { return u < from ? (3 * u - 2 - 1 / u) * (from - u) : 0; }
static double brake2(double u, double from) {
  return u < from ? 1 / u + 2 - 3 * u + (1 / (u * u) + 3) * (from - u) : 0;
}

struct Solver::Self {
  Scene s;
  Options o;
  int n = 0, c = 0;
  std::vector<V3> x, v, x0, y, goal, d, grad;
  std::vector<double> mass, point; // point: area a point stands for
  std::vector<char> held;

  // Force per width of a thread direction over its extension. Crimped threads
  // straighten first and pull afterwards: F = k e / (1 - e / l), which two
  // numbers of the Kawabata tensile test fix, extension at the full load and
  // linearity. Past the tested load it goes on along its tangent.
  struct Thread {
    double k = 0, bow = 0, end = 0; // stiffness at 0, end / l, tested extension
    Thread() = default;
    Thread(double mean, double linearity, double load) {
      auto lt = [](double r) { return 2 * (1 - r) * (-r - std::log1p(-r)) / (r * r); };
      double a = 1e-3, b = .999;
      if (linearity < lt(a) && mean > 0) {
        for (int j = 0; j < 60; j++)
          bow = (a + b) / 2, (lt(bow) > linearity ? a : b) = bow;
        end = load / mean;
      }
      k = mean * (1 - bow);
    }
    struct At { double force, slope, energy; };
    At operator()(double e) const {
      if (e <= 0 || bow == 0)
        return {k * e, k, k * e * e / 2};
      double q = std::min(e, end), t = bow * q / end, l = end / bow, over = e - q;
      double f = k * q / (1 - t), g = k / ((1 - t) * (1 - t));
      double w = t < 1e-3 ? k * q * q * (.5 + t / 3 + t * t / 4) : k * l * l * (-t - std::log1p(-t));
      return {f + g * over, g, w + f * over + g * over * over / 2};
    }
  };

  // A mean that is exactly what all have if they have the same.
  struct Mean {
    double first = 0, off = 0, all = 0;
    void add(double v, double weight) {
      if (!(all > 0))
        first = v;
      off += weight * (v - first), all += weight;
    }
    operator double() const { return all > 0 ? first + off / all : first; }
  };

  // Stretch: rest frame of each triangle and its matrix slots.
  struct Sheet {
    double b[3][2]{}; // weights of the corners in the warp and weft vectors
    double area = 0, shear = 0, damp = 0;
    Thread k[2];                    // along warp and weft
    double bend[2]{};                 // N m, the same
    double own[2]{};                  // holds the triangle's strain to the mean around it
  };
  std::vector<Sheet> el;
  std::vector<double> before; // strains at the start of the step

  // Thread strain is the mean over the triangles around a point. Taken in each
  // triangle it asks two things of twice as many triangles as there are
  // points, which only have three freedoms each, and cloth whose edges do not
  // follow the threads locks. (Nodal averaging, Dohrmann et al. 2000. Patterns
  // the mean cannot see keep the stiffness that the fabric has in shear.)
  // In compression a thread between two points of the mesh buckles at Euler's
  // load, which the mesh cannot show. It carries no more than that (Choi and Ko
  // 2002; the relaxed energy of tension fields, Pipkin 1986). On a fine mesh the
  // load is out of reach and the points show the buckles themselves. On a coarse one
  // it is next to nothing, and a sheet that falls would vanish in waves nobody sees. But no such wave
  // is longer than the cloth's bending length, (B / weight)^(1/3) (Peirce 1930):
  // cloth's own weight lays longer ones down, and they show.
  // Both together, for strains e and their mean m, with the law W of a thread:
  // the mean of own (e - m)^2 / 2 + W(m), which is that of own e^2 / 2, taken in
  // the triangles, and of W(m) - own m^2 / 2, taken here.
  struct Patch {
    double area = 0, k[2]{}, own[2]{}, buckle[2]{}; // N/m
    Mean damp; // s
    Thread::At squash(double e, int a) const {
      double f = buckle[a], all = k[a];
      if (!(all > 0) || !(f > 0))
        return {all * e, all, all * e * e / 2};
      double t = std::expm1(all * e / f);
      return {f * t, all * (1 + t), f * f / all * t - f * e};
    }
  };
  std::vector<Patch> patch;
  Csr ring;                   // patch -> points, itself included
  std::vector<int> ringSlot;  // 9 a triangle: slot of point j in patch of corner i
  std::vector<std::array<V3, 2>> lean; // derivative of the mean strains
  std::vector<std::array<double, 2>> mean, pull, rise, work; // rise: slope, work: energy
  Csr seen; // point -> its slots in all rings
  std::vector<int> ringOf;    // slot -> patch
  std::vector<std::array<double, 3>> now3; // strains of the triangles
  Csr corner;                 // point -> triangle * 4 + corner
  Csr mesh;                   // pattern of the stretch matrix
  std::vector<int> slot;      // 9 a triangle
  std::vector<M3> block;
  Csr entry; // matrix entry -> triangle * 16 + pair
  Bend bend;

  // Contact.
  std::vector<Tri> face;
  std::vector<std::array<int, 2>> edge;
  int clothFaces = 0, clothEdges = 0;
  std::vector<double> half; // half thickness of a point's layer
  std::vector<double> edgeArea;
  Tree faceTree[2], edgeTree[2]; // cloth, body

  // Surfaces that cut each other. The points around such a place are loose:
  // among themselves they may pass, and the curve of the cut is drawn tight.
  std::vector<char> loose;
  // Pairs that come out of a cut, or touch when the scene starts, are too close
  // for the barrier. A plain spring first takes them to half their reach. It has
  // the form of a landing brake, so it is kept among the friction contacts.
  struct Rub;
  struct Bag;
  std::vector<char> fresh;                     // points that were loose
  std::map<std::array<int, 5>, Rub> parting;
  bool tangled = false, coming = false, look = true; // coming: it was when the step began, look: for crossings at the start
  bool begins = true; // nothing has moved yet, or a body has just appeared
  bool newly = false; // in the call in which it does
  // The curve's pull on each point, strength / 2 |x - lure|^2. One that is
  // pulled with the whole tension goes one row of triangles a step.
  std::vector<V3> lure;
  std::vector<double> strength;
  std::map<int, V3> shift; // m that a solid goes in this step to come out of something
  V3 shifted(int i) const {
    auto at = shift.empty() || !matter[i] ? shift.end() : shift.find(matter[i]);
    return at == shift.end() ? V3{} : at->second;
  }
  double haul = 0, lift = 0, row = 0, curve0 = 0, depth0 = 0; // haul: share of what holds cloth together that it is pulled with, lift: the same of solids. How much was left then. row: mean edge length
  Winding wind;
  std::vector<int> homes; // all of them, sorted
  Shell shell;
  int drawn = 0;             // body points as given
  std::vector<V3> shape;     // where they were last
  std::vector<V3> still;     // rest position of every point
  std::vector<char> where;   // body points: 0 in view, 1 inside another part, 2 between, 3 on no face any more (Shell::cut), nothing touches it
  std::vector<V3> origin;    // where what is at each point now started the step
  Tree bodyTree;             // of the drawn triangles
  std::vector<int> home; // winding number where this piece of cloth belongs
  std::vector<char> astray; // cloth points on the wrong side of a body
  std::vector<char> lost;   // of these the ones that know a way out

  // Flesh. Where body parts leave cloth between them no room, their points there
  // leave the given path and give way to it, with this force. The rest of the
  // body has 0 and is rigid.
  std::vector<double> yield; // N
  std::vector<V3> was;       // the last path points
  double skin = 0, depth = 0, start = 0;
  std::vector<M3> firm; // its stiffness

  // Pressure over distance from the path: it holds within a tenth of the cloth's
  // thickness until the limit is reached, and from there on is nearly level.
  double flesh(int i, const std::vector<V3> &x) const {
    double u = norm(x[i] - goal[i]);
    return yield[i] * (sqrt(u * u + start * start) - start + u * u / (2 * depth));
  }

  // Body triangles that leave some place on the cloth nowhere to go in this step:
  // no small shift keeps it a thickness clear of all that is about to be around
  // it. Small is what it can slip out of a closing wedge; in one narrower than
  // the angle of friction it is stuck.
  void squeezed(std::vector<char> &tight) {
    // Where the skin that is here now goes. The point itself may be put elsewhere on it.
    auto ahead = [&](int k) { return x[k] + goal[k] - origin[k]; };
    std::vector<Box> box(face.size() - clothFaces);
    std::vector<double> go(box.size()), pace(box.size()); // to the path, along it
    each(box.size(), [&](int64_t i) {
      for (int k : face[clothFaces + i]) {
        box[i].add(x[k]), box[i].add(ahead(k));
        go[i] = std::max(go[i], norm(ahead(k) - x[k]));
        pace[i] = std::max(pace[i], norm(goal[k] - origin[k]));
      }
    });
    faceTree[1].refit(box);
    double slip = std::max(.05, std::min(friction, slippery * (s.grip.empty() ? s.bodyFriction : *std::min_element(s.grip.begin(), s.grip.end()))));
    std::vector<std::vector<int>> found(clothFaces);
    each(clothFaces, [&](int64_t i) {
      auto &t = face[i];
      if (lost[t[0]] || lost[t[1]] || lost[t[2]] || bits(lets.face, i) & 2)
        return;
      Box b;
      for (int k : t)
        b.add(x[k]);
      b.grow(2 * skin);
      std::vector<int> by;
      faceTree[1].walk(b, [&](int g) { by.push_back(g); });
      if (by.size() < 2)
        return;
      const bool solid = inside.firm(t[0]) > 0; // may be pressed closer than its thickness: no closer than now will do
      V3 q[4] = {{}, x[t[0]], x[t[1]], x[t[2]]};
      const Pair whole{{0, 1, 2, 3}, false, 1, skin, 0, 0};
      std::vector<V3> place = {q[1], q[2], q[3], (q[1] + q[2]) * .5, (q[2] + q[3]) * .5,
                               (q[3] + q[1]) * .5, (q[1] + q[2] + q[3]) * (1 / 3.)};
      for (int g : by) // and where corners of the body point at it
        for (int k : face[clothFaces + g]) {
          q[0] = x[k];
          if (Near a = nearest(whole, q); a.d < 2 * skin + go[g])
            place.push_back(q[0] - a.n * a.d);
        }
      struct Side { V3 n; double gap; int f; };
      std::vector<Side> side;
      for (V3 p : place) {
        side.clear();
        double far = 0;
        bool ok = true;
        for (int g : by) {
          auto &u = face[clothFaces + g];
          V3 z[4] = {p, x[u[0]], x[u[1]], x[u[2]]};
          Near a = nearest(whole, z);
          if (!(a.d < 2 * skin + go[g]) || !(a.d > 0))
            continue;
          V3 to;
          for (int j = 0; j < 3; j++)
            to += ahead(u[j]) * std::abs(a.w[j + 1]);
          side.push_back({a.n, dot(a.n, p - to) - (solid ? std::min(skin, a.d) : skin), clothFaces + g});
          ok &= side.back().gap >= -.1 * skin;
          far = std::max(far, pace[g]);
        }
        if (ok)
          continue;
        far = skin + far * sqrt(1 + 1 / (slip * slip));
        V3 move;
        for (int j = 0; j < 50; j++) {
          bool any = false;
          for (auto &a : side)
            if (double g = a.gap + dot(a.n, move); g < 0)
              move += a.n * -g, any = true;
          if (!any)
            break;
          if (double l = norm(move); l > far)
            move = move * (far / l);
        }
        // Whoever was served last looks fine, so go round once more and note
        // who still has to push.
        for (int turn = 0; turn < 2; turn++)
          for (auto &a : side)
            if (double g = a.gap + dot(a.n, move); g < -.1 * skin)
              move += a.n * -g, found[i].push_back(a.f);
      }
    });
    for (auto &a : found)
      for (int f : a)
        for (int k : face[f])
          tight[k] = 1;
  }

  // Skin in view holds its place up to 300 kPa, the pressure at which it begins to
  // hurt (algometry of healthy adults, 140 to 300 kPa). No garment presses harder.
  // Where body parts meet and leave cloth no room something has to give, and that is
  // what is inside another part.
  double firmness(int i) const { return (where[i] == 1 ? o.flesh : 3e5) * point[i]; }
  // Solids do press harder, when they fall on an edge. Their own skin gives way before this does.
  double bearing(const Pair &p, int i) const {
    double most = 3e5;
    for (int j = 0; j < 4; j++)
      if (int k = p.v[j]; k < c)
        most = std::max(most, 30 * inside.firm(k));
    return where[i] == 1 && most <= 3e5 ? firmness(i) : most * point[i];
  }

  // Contact is made as firm as its load asks for. Where the load presses it to
  // less than a tenth of its reach it is made firmer until it rests at a fifth, or
  // the last bit of the gap would have to carry the load and nothing could slide
  // there. In every step it may halve again. This moves the gap at rest, not the
  // forces. Only once all forces are in balance: on the way there a contact is often
  // pressed that far for a moment, and firmer it would press its neighbours, and
  // they theirs.
  std::vector<double> firmer;
  std::vector<char> onPath; // skin that is where it should be, for the card
  double grasp(const Pair &p) const {
    double f = 1;
    for (int k : p.v)
      if (k < c)
        f = std::max(f, firmer[k]);
    return f * o.pressure;
  }
  bool harden() {
    std::vector<double> more(c, 1);
    bool any = false;
    for (size_t i = 0; i < pair.size(); i++)
      if (double u = pair[i].gap(near[i].d); u < .1)
        for (int j = 0; j < 4; j++)
          if (int k = pair[i].v[j]; k < c && near[i].w[j] != 0 && firmer[k] < 1e6)
            more[k] = std::max(more[k], barrier1(u) / barrier1(.2)), any = true;
    if (!any)
      return false;
    for (int i = 0; i < c; i++)
      firmer[i] = std::min(more[i] * firmer[i], 1e6);
    each(pair.size(), [&](int64_t i) { pair[i].push = grasp(pair[i]), land(pair[i]); });
    return true;
  }

  // Whatever was foreseen: rigid skin that is pressed harder than it can hold
  // gives way too. Cloth must be stuck between it and something else.
  bool jammed() {
    std::vector<double> stuck(n);
    for (size_t i = 0; i < pair.size(); i++)
      if (auto &p = pair[i]; p.body && near[i].d < p.reach) {
        double push = p.push * barrier1(p.gap(near[i].d));
        for (int j = 0; j < 4; j++)
          if (int k = p.v[j]; k >= c && held[k] && near[i].w[j] != 0)
            if (double b = bearing(p, k); -push * point[k] > b)
              stuck[k] = std::max(stuck[k], b);
      }
    int count = 0;
    for (int i = c; i < n; i++)
      if (stuck[i] > 0)
        yield[i] = stuck[i], held[i] = 0, count++;
    r.soft += count;
    if (count && o.log)
      printf("  %d body points were pressed too hard\n", count);
    return count;
  }

  void soften() {
    std::vector<char> tight(n), over(n);
    squeezed(tight);
    // What has given way stays soft as long as another part has taken its place.
    for (int f = clothFaces; f < int(face.size()); f++) {
      auto &t = face[f];
      if (where[t[0]] && where[t[1]] && where[t[2]])
        for (int k : t)
          over[k] |= yield[k] > 0;
    }
    r.soft = 0;
    for (int i = c; i < n; i++) {
      double full = firmness(i);
      double last = yield[i];
      // Inside another part it gets firmer from step to step. What comes into view
      // is as firm as all that is in view, at once.
      double next = where[i] == 1 && last > 0 ? 2 * last : std::max(2 * last, full);
      if (tight[i] || over[i])
        yield[i] = std::min(next, full);
      else if (last > 0) // harder and harder until it is back
        yield[i] = norm(x[i] - was[i]) < start ? 0 : next;
      held[i] = !(yield[i] > 0);
      r.soft += !held[i];
    }
  }
  std::vector<Box> room;         // where a point may go before a new search
  std::vector<Pair> pair;
  std::vector<Near> near;

  struct Spring { // contact or friction in the linear system
    int v[4]{};
    double w[4]{};
    M3 k;
  };
  std::vector<Spring> spring;
  std::vector<std::array<V3, 4>> push;
  // Second derivative of the distance, times the contact's force: how a contact
  // turns, and how the closest place slides along both sides. A pushing contact
  // is unstable sideways, so this is mostly negative. Without it the rounds creep
  // where strong forces act over short distances. For the first springs.
  using Block = std::array<std::array<M3, 4>, 4>;
  std::vector<Block> turn;
  std::vector<std::array<V3, 4>> turned;

  // With r = sum w(s) x, d = |r| and s at the smallest d, eliminating s leaves
  //   A - B C^-1 B', A = (1 - nn') ww' / d, B = w t / d + w' n, C = t t' / d
  // where t = sum w' x. Only weights that aren't at an end move.
  static Block sliding(const Pair &p, const Near &q, const V3 *x, double force) {
    double s[2][4]{};
    V3 t[2];
    int m = 0;
    auto add = [&](int plus, int minus) {
      s[m][plus] = 1, s[m][minus] = -1;
      t[m] = x[p.v[plus]] - x[p.v[minus]], m++;
    };
    if (p.edges) {
      if (q.w[0] != 0 && q.w[1] != 0)
        add(1, 0);
      if (q.w[2] != 0 && q.w[3] != 0)
        add(2, 3);
    } else {
      int on = 0;
      for (int j = 1; j < 4; j++)
        if (q.w[j] != 0 && on++ == 0)
          for (int k = j + 1; k < 4; k++)
            if (q.w[k] != 0)
              add(j, k);
    }
    double g[2][2]{}, a = dot(t[0], t[0]), b = dot(t[0], t[1]), c = dot(t[1], t[1]);
    if (m == 2) {
      double det = a * c - b * b;
      if (det > 1e-12 * a * c)
        g[0][0] = c / det, g[1][1] = a / det, g[0][1] = g[1][0] = -b / det;
      else
        m = 1; // parallel edges: any place along them will do
    }
    if (m == 1)
      g[0][0] = 1 / a;
    Block h;
    M3 side = eye(1 / q.d) + outer(q.n, q.n) * (-1 / q.d);
    for (int j = 0; j < 4; j++)
      for (int k = 0; k < 4; k++)
        h[j][k] = side * (q.w[j] * q.w[k]);
    for (int e = 0; e < m; e++)
      for (int f = 0; f < m; f++)
        for (int j = 0; j < 4; j++)
          for (int k = 0; k < 4; k++)
            h[j][k] += outer(t[e] * (q.w[j] / q.d) + q.n * s[e][j],
                             t[f] * (q.w[k] / q.d) + q.n * s[f][k]) * (-q.d * g[e][f]);
    for (auto &l : h)
      for (auto &k : l)
        k = k * force;
    return h;
  }
  Csr at; // point -> spring * 4 + corner
  struct Rub {
    int v[4]{};
    double w[4]{};
    V3 n;
    double area = 0;
    double force = 0; // friction coefficient times normal force
    int edges = 0;
    double brake = 0;  // N s/m, only on pairs that are being parted
    double before = 0; // gap along n at the start of the step, at most the reach
    double soak(double gap) const { return std::min(0., gap - before); }
    double reach = 0;
    V3 u;     // slip so far
    V3 kept;  // of it what it had given when the step began
    bool parting = false;
  };
  std::vector<Rub> rub;
  // Friction is a spring before it slides. One that began anew in each step would give a little in each, and cloth that
  // hangs on friction, or is pressed out of a closing fold, would creep for ever. So a pair hands on how far it has given,
  // in parts of what it gives before it slides. From one frame to the next that is forgotten: a saved cloth needs no more
  // than its places and speeds, and what is given once a frame can't be seen.
  std::map<std::array<int, 5>, V3> handed;
  V3 given(const Rub &p) const {
    V3 u = p.kept;
    for (int k = 0; k < 4; k++)
      u += (x[p.v[k]] - origin[p.v[k]]) * p.w[k];
    return u - p.n * dot(u, p.n);
  }
  void stick() {
    handed.clear();
    for (auto &p : rub)
      if (!p.parting && p.force > 0) {
        V3 u = given(p);
        handed[{p.v[0], p.v[1], p.v[2], p.v[3], p.edges}] = u * (1 / std::max(norm(u), o.slip * h));
      }
  }

  struct Seam {
    int a = 0, b = 0;
    double from = 0, time = 0, force = 0; // at the start, until closed, that draws
    double length = 0;         // now
    bool knot = false;
    // Energy, force and stiffness at a distance l. With the force at its limit
    // the parabola that has its low point where the thread wants to be lies above.
    std::array<double, 3> pull(double l, double k) const {
      double z = l - length;
      if (z <= 0)
        return {};
      if (knot || k * z <= force)
        return {k * z * z / 2, k * z, k};
      return {force * z - force * force / (2 * k), force, force / z};
    }
  };
  std::vector<Seam> seam;
  double clock = 0; // s
  // m2, the cloth that a point stands for. One without a triangle has none: what its mass would be of cloth.
  double covers(int i) const {
    double kg = s.fabrics[wears[i]].density; // 0: a net's
    return point[i] > 0 || !(kg > 0) ? point[i] : mass[i] / kg;
  }
  double hold(const Seam &k) const { return (holds[k.a] + holds[k.b]) / 2; } // N/m, closed
  double closed(const Seam &k) const { // m, how far apart its ends stay
    auto thick = [&](int i) { return half[i] > 0 ? half[i] : s.fabrics[wears[i]].thickness / 2; };
    return std::min(k.from, thick(k.a) + thick(k.b));
  }
  std::vector<Mean> holds;    // of the cloth around each point, both threads, N/m
  std::vector<Mean> drag;     // of each point, 1/s

  void sew(double t) {
    for (auto &k : seam) {
      const double shut = closed(k);
      k.knot |= t >= 0 && norm(x[k.a] - x[k.b]) <= 2 * shut;
      double u = k.time > 0 && !k.knot ? std::clamp(t / k.time, 0., 1.) : 1;
      double left = u < .5 ? 1 - 2 * u * u : 2 * (1 - u) * (1 - u);
      k.length = std::max(shut, k.from * left);
    }
  }

  double h = 0;
  std::vector<double> span;  // of time over which the new force acts
  std::vector<double> inert; // inertia and air drag, per mass
  struct {
    double h = 0;
    std::vector<V3> x, v, a; // start of the last step, acceleration before it
    std::vector<char> touched;
  } past;
  std::vector<V3> base;
  Report r;

  Self(const Scene &scene, Options opt) : s(scene), o(opt) {
    n = s.rest.size(), c = s.cloth;
    auto fits = [](auto &a, size_t m, const char *what) {
      if (!a.empty() && a.size() != m)
        throw std::runtime_error(std::string(what) + ": wrong count");
    };
    fits(s.start, c, "start"), fits(s.shrink, s.sheet.size(), "shrink"), fits(s.tie, c, "tie"), fits(s.ghost, s.sheet.size(), "ghost"), fits(s.twin, c, "twin");
    fits(s.mass, c, "mass"), fits(s.drag, c, "drag"), fits(s.calm, c, "calm");
    fits(s.grip, n - c, "grip"), fits(s.layer, n - c, "layer"), fits(s.blown, s.sheet.size(), "blown");
    x = goal = s.rest;
    std::copy(s.start.begin(), s.start.end(), x.begin()), goal = x;
    v.assign(n, {});
    grad.assign(n, {});
    d.assign(n, {});
    mass.assign(n, 0), point.assign(n, 0), half.assign(n, s.bodyThickness / 2);
    held.assign(n, 1);
    for (int i = 0; i < c; i++)
      held[i] = s.pinned.empty() ? 0 : s.pinned[i], half[i] = 0;
    int kinds = s.fabrics.size();
    if (s.loads.size() != 1 && int(s.loads.size()) != kinds || !s.between.empty() && s.between.size() != size_t(kinds) * kinds || !s.away.empty() && int(s.away.size()) != kinds)
      throw std::runtime_error("loads, friction between fabrics or distance from bodies: wrong count");
    wears.assign(c, 0);
    for (size_t t = s.sheet.size(); t-- > 0;)
      for (int k : s.sheet[t])
        wears[k] = s.fabric.empty() ? 0 : s.fabric[t];
    for (auto &k : s.cells) // what is in a solid is slowed by the air as its skin is
      for (int i : k.corner)
        wears[i] = std::max(0, kinds - int(s.stuffs.size())) + k.stuff;
    thin = 1e300;
    for (auto &f : s.fabrics)
      thin = std::min(thin, f.thickness), grab.push_back(std::max(f.warp, f.weft)), slippery = std::min(slippery, f.grip);
    std::vector<Rigid> rigidity;
    std::vector<std::vector<int>> star(n);
    holds.resize(c), drag.resize(c);
    if (!s.times.empty() && s.times.size() != s.sheet.size())
      throw std::runtime_error("times: wrong count");
    if (s.skin < 0 || s.net < 0 || s.skin + s.net > int(s.sheet.size()))
      throw std::runtime_error("skin: wrong count");
    const size_t flat = s.sheet.size() - s.skin - s.net;
    for (size_t t = 0; t < flat; t++) {
      auto &f = s.fabrics[s.fabric.empty() ? 0 : s.fabric[t]];
      V3 p[3], e1, e2, nn;
      for (int k = 0; k < 3; k++)
        p[k] = s.rest[s.sheet[t][k]];
      frame(p, e1, e2, nn);
      V3 g = e1;
      if (!s.grain.empty())
        for (V3 a : {s.grain[t], V3{0, 1, 0}, V3{0, 0, 1}}) // one that is square to the cloth has no direction in it, but rounds to some
          if (V3 b = a - nn * dot(a, nn); norm(b) > 1e-6 * norm(a)) {
            g = unit(b);
            break;
          }
      V3 w = cross(nn, g);
      Sheet e{};
      V2 q[3];
      for (int k = 0; k < 3; k++)
        q[k] = {dot(p[k] - p[0], g), dot(p[k] - p[0], w)};
      double twice = cross(q[1] - q[0], q[2] - q[0]);
      if (!(twice > 0))
        throw std::runtime_error("a cloth triangle has no area");
      double size = s.shrink.empty() ? 1 : s.shrink[t]; // the mass stays
      const V3 more = s.times.empty() ? V3{1, 1, 1} : s.times[t];
      if (!(size > 0))
        throw std::runtime_error("cloth shrinks to nothing");
      for (int k = 0; k < 3; k++) {
        V2 u = q[(k + 2) % 3] - q[(k + 1) % 3];
        e.b[k][0] = -u.y / twice / size, e.b[k][1] = u.x / twice / size;
        int a = s.sheet[t][k];
        mass[a] += f.density * twice / 6;
        holds[a].add((f.warp + f.weft) / 2 * more.x, twice), drag[a].add(f.drag, f.density * twice);
        point[a] += twice / 6;
        half[a] = std::max(half[a], f.thickness / 2);
        star[a].push_back(t * 4 + k);
      }
      e.area = twice / 2 * size * size;
      e.k[0] = Thread(f.warp, f.linearity, f.load), e.k[1] = Thread(f.weft, f.linearity, f.load);
      e.k[0].k *= more.x, e.k[1].k *= more.x; // as so many of them side by side
      e.shear = f.shear * more.y, e.damp = f.damping;
      e.bend[0] = f.bendWarp * more.z, e.bend[1] = f.bendWeft * more.z;
      for (int a = 0; a < 2; a++)
        e.own[a] = std::min(e.k[a].k, e.shear);
      viscous |= f.damping > 0;
      if (double &most = grab[s.fabric.empty() ? 0 : s.fabric[t]]; more.x > 1)
        most = std::max(most, std::max(f.warp, f.weft) * more.x);
      el.push_back(e);
      rigidity.push_back({e.bend[0], e.bend[1], g, f.flat, size, f.damping});
    }
    for (size_t t = flat; t < s.sheet.size(); t++) {
      auto &k = s.sheet[t];
      const double thick = s.fabrics[s.fabric.empty() ? 0 : s.fabric[t]].thickness;
      double third = norm(cross(s.rest[k[1]] - s.rest[k[0]], s.rest[k[2]] - s.rest[k[0]])) / 6;
      if (slim(k)) // a wire is as wide as it is thick, a point too
        third = thick * std::max({thick, norm(s.rest[k[1]] - s.rest[k[0]]), norm(s.rest[k[2]] - s.rest[k[0]])}) / 3;
      for (int a : k)
        point[a] += third, half[a] = std::max(half[a], thick / 2);
    }
    netted.assign(c, 0);
    for (size_t t = flat; t < flat + s.net; t++)
      for (int k : s.sheet[t])
        netted[k] = 1;
    for (auto &k : s.struts)
      if (netted[k.a] && netted[k.b])
        grab[wears[k.a]] = std::max({grab[wears[k.a]], k.pull, k.push});
    inside.start(s, c);
    for (int i = 0; i < c; i++) {
      auto &f = s.fabrics[wears[i]];
      if (!s.drag.empty())
        drag[i] = {s.drag[i]};
      else if (!(drag[i].all > 0)) // no cloth around it
        drag[i].first = f.drag;
      if (!(holds[i].all > 0))
        holds[i].first = (f.warp + f.weft) / 2;
    }
    laden.assign(c, 0);
    for (int i = 0; i < c; i++)
      mass[i] += inside.mass(i) + (s.mass.empty() ? 0 : s.mass[i]);
    // Where a net touches is as firm as it is heavy. By its area alone a heavy wire would sink in: with this much behind it
    // the nominal pressure of contact carries ten times its weight.
    constexpr double behind = 100; // kg/m2
    for (int i = 0; i < c; i++)
      if (netted[i])
        point[i] = std::max(point[i], mass[i] / behind);
    for (int i = 0; i < c; i++)
      laden[i] = point[i] > 0 ? std::max(mass[i] / point[i], inside.behind(i)) : 0; // corners of cubes have no skin
    bend = bending(c, s.rest, {s.sheet.begin(), s.sheet.begin() + flat}, rigidity);
    list(corner, star);
    pattern();
    patches();
    drawnOut();
    gust = s.wind;
    firmer.assign(c, 1);
    if (!s.thread.empty() && s.thread.size() != s.seams.size())
      throw std::runtime_error("thread: wrong count");
    for (auto [a, b] : s.seams) {
      double l = norm(x[a] - x[b]);
      // A point on the rim has half a cell.
      double width = sqrt(covers(a) + covers(b));
      seam.push_back({a, b, l, sqrt(2 * l / 9.81), std::min(s.sewing * width, s.thread.empty() ? 1e300 : s.thread[seam.size()])});
    }

    face = s.sheet;
    clothFaces = face.size();
    bags();
    still = s.rest;
    tie = s.tie, tie.resize(c);
    edges(0);
    clothEdges = edge.size();
    opened();
    if (s.net) { // the edges of a net share what its points have
      std::vector<int> times(c);
      for (auto &e : edge)
        times[e[0]]++, times[e[1]]++;
      for (int e = 0; e < clothEdges; e++)
        if (auto [a, b] = edge[e]; netted[a] && netted[b])
          edgeArea[e] = point[a] / times[a] + point[b] / times[b];
    }
    plant(0);
    shape = {s.rest.begin() + c, s.rest.end()};
    drawn = n - c;
    shell.start(drawn, s.body, c);
    dress();
    for (int e = 0; e < clothEdges; e++)
      row += norm(x[edge[e][1]] - x[edge[e][0]]) / clothEdges;
    row = row > 0 ? row : .01; // points alone: bodies are cut finer down to this
    for (size_t k = 0; k < s.stuffs.size(); k++)
      grab[kinds - s.stuffs.size() + k] = s.stuffs[k].young * row;
    // Cloth is never quite even. A sheet drawn perfectly flat would not know to
    // which side to fold and be pushed together in its own plane.
    std::vector<V3> up(c);
    for (size_t e = 0; e < flat; e++)
      for (auto &t = s.sheet[e]; int k : t)
        up[k] += cross(x[t[1]] - x[t[0]], x[t[2]] - x[t[0]]);
    std::mt19937 dice(1);
    for (int i = 0; i < c; i++)
      if (double e = 1e-3 * s.fabrics[wears[i]].thickness * (dice() / 2147483648. - 1), l = norm(up[i]); l > 0 && !held[i])
        x[i] += up[i] * (e / l);
    loose.assign(n, 0), lure = x, strength.assign(n, 0);
    lost.assign(c, 0), astray.assign(c, 0), deep.assign(c, 0), engulfed.assign(c, 0), yield.assign(n, 0);
    skin = (thin + s.bodyThickness) / 2;
    if (!s.away.empty()) {
      skin = 1e300;
      for (auto [far, share] : s.away)
        skin = std::min(skin, far + share * s.bodyThickness / 2);
    }
    start = skin / 10;
    for (size_t e = clothEdges; e < edge.size(); e++)
      depth += norm(x[edge[e][1]] - x[edge[e][0]]) / (edge.size() - clothEdges);
    depth = depth > 0 ? depth : row; // no body, but held cloth may give way, or only threads of it
    weave();
    settleHome();
  }

  std::vector<char> netted;   // points of nets
  static bool slim(const Tri &t) { return t[0] == t[1] || t[1] == t[2] || t[2] == t[0]; }
  std::vector<int> matter; // which solid or net a point is of, 0: none
  // Skin of one solid that is drawn through itself, a limb stuck into a trunk, or that touches itself. It hangs on the same matter and
  // moves as that does, so there it stays as drawn: of these points those don't hold each other off that are drawn closer than the skin
  // is thick. By point which place, 0: none.
  std::vector<int> woven;
  template <class T> bool together(const T &points, int with) const {
    if (woven.empty() || with >= c || !woven[with])
      return false;
    for (int i : points)
      if (i >= c || woven[i] != woven[with])
        return false;
    return true;
  }
  std::vector<V3> outward; // where the skin of a solid faces at rest, by point, away from the matter. Of a net either side
  std::vector<char> insideOut; // by point: its solid is drawn so
  static constexpr double facing = .3; // cosine: skin beside other skin sees it at its rim, near 0
  // Are both sides of one solid, drawn closer than it is thick, and is it not air that lies between, each in front of the other as two lips
  // are? What lies beside each other in the same skin, or has matter between, hangs on that and is let go. `q`: the pair at rest.
  bool letGo(const Pair &p, const Near &q) const {
    if (int k = matter.empty() ? 0 : matter[p.v[0]]; !k || k != matter[p.v[3]] || !(q.d < p.reach))
      return false;
    if (together(p.v, p.v[0]))
      return true;
    V3 a, b;
    for (int j = 0; j < (p.edges ? 2 : 1); j++)
      a += outward[p.v[j]] * std::abs(q.w[j]);
    if (p.edges)
      b = outward[p.v[2]] * std::abs(q.w[2]) + outward[p.v[3]] * std::abs(q.w[3]);
    else
      b = cross(still[p.v[2]] - still[p.v[1]], still[p.v[3]] - still[p.v[1]]) * (insideOut[p.v[1]] ? -1 : 1);
    double to = -dot(a, q.n), from = dot(b, q.n);
    if (netted[p.v[0]]) {
      if (!(norm(a) > 0 && norm(b) > 0))
        return false; // a wire has no side at all, so it is always air
      to = std::abs(to), from = std::abs(from);
    }
    return !(to > facing * norm(a) && from > facing * norm(b));
  }
  // Calls look(pair) for each point and edge of one triangle with those of the other, but for corners they share. True ends it.
  template <class F> bool any(const Tri &f, const Tri &g, F look) const {
    auto at = [&](Pair p) {
      for (int i = 0; i < (p.edges ? 2 : 1); i++)
        for (int j = p.edges ? 2 : 1; j < 4; j++)
          if (p.v[i] == p.v[j])
            return false;
      p.reach = reach(f[0], g[0]);
      return look(p, nearest(p, still.data()));
    };
    for (int i = 0; i < 3; i++) {
      if (at({{f[i], g[0], g[1], g[2]}, false}) || at({{g[i], f[0], f[1], f[2]}, false}))
        return true;
      for (int j = 0; j < 3; j++)
        if (at({{f[i], f[(i + 1) % 3], g[j], g[(j + 1) % 3]}, true}))
          return true;
    }
    return false;
  }
  // Whether these triangles go through each other at rest or touch, but for corners they share.
  static constexpr double drawnOn = .001; // of the reach: drawn closer than this is drawn on each other
  bool through(const Tri &f, const Tri &g) const {
    Cut k[2];
    return any(f, g, [&](const Pair &p, const Near &q) { return q.d <= drawnOn * p.reach; }) || cut(still.data(), f, g, k);
  }
  // What may go through each other: the very pairs that contact lets go, or triangles would count as tangled that nothing holds apart.
  bool inWeave(const Tri &f, const Tri &g) const {
    if (matter.empty() || f[0] >= c || g[0] >= c || !matter[f[0]] || matter[f[0]] != matter[g[0]]) // from c on it is a body
      return false;
    bool near = false;
    if (any(f, g, [&](const Pair &p, const Near &q) { return q.d < p.reach && (near = true, !letGo(p, q)); }))
      return false;
    return near || together(f, f[0]) && together(g, f[0]) && through(f, g);
  }
  struct Sets {
    std::vector<int> root;
    Sets(int m) : root(m) { std::iota(root.begin(), root.end(), 0); }
    int of(int i) {
      while (root[i] != i)
        i = root[i] = root[root[i]];
      return i;
    }
    void join(int a, int b) { root[of(a)] = of(b); }
  };
  void weave() {
    if (inside.none() && !s.net)
      return;
    Sets solid(c), place(c);
    for (auto &k : s.cells)
      for (int i : k.corner)
        solid.join(i, k.corner[0]);
    for (auto &k : s.hangs)
      for (int j = 0; j < 11; j++)
        if (k.w[j] != 0)
          solid.join(k.v[j], k.v[3]);
    for (int t = clothFaces - s.skin - s.net; t < clothFaces - s.skin; t++)
      for (int i : s.sheet[t])
        solid.join(i, s.sheet[t][0]);
    for (auto &k : s.struts)
      if (netted[k.a] && netted[k.b])
        solid.join(k.a, k.b);
    matter.assign(c, 0);
    for (int i = 0; i < c; i++)
      if (inside.firm(i) > 0 || netted[i])
        matter[i] = 1 + solid.of(i);
    for (auto &k : s.cells)
      for (int i : k.corner)
        matter[i] = 1 + solid.of(i);
    outward.assign(c, V3()), insideOut.assign(c, 0);
    std::vector<double> room(c);
    for (int f = 0; f < clothFaces; f++)
      if (auto &t = face[f]; matter[t[0]]) {
        const V3 z = cross(still[t[1]] - still[t[0]], still[t[2]] - still[t[0]]);
        room[solid.of(t[0])] += dot(still[t[0]] - still[solid.of(t[0])], z);
        if (norm(z) > 0)
          for (int j = 0; j < 3; j++) {
            const V3 a = still[t[(j + 1) % 3]] - still[t[j]], b = still[t[(j + 2) % 3]] - still[t[j]];
            outward[t[j]] += unit(z) * std::atan2(norm(cross(a, b)), dot(a, b));
          }
      }
    for (int i = 0; i < c; i++)
      if (matter[i] && !netted[i] && room[solid.of(i)] < 0)
        insideOut[i] = 1, outward[i] = outward[i] * -1;
    for (V3 &n : outward)
      if (norm(n) > 0)
        n = unit(n);
    std::vector<Box> box(clothFaces);
    for (int f = 0; f < clothFaces; f++)
      for (int k : face[f])
        box[f].add(still[k]);
    faceTree[0].refit(box);
    for (int f = 0; f < clothFaces; f++)
      box[f].grow(half[face[f][0]]);
    std::vector<char> in(c), ring;
    for (int f = 0; f < clothFaces; f++)
      if (matter[face[f][0]])
        faceTree[0].walk(box[f], [&](int g) {
          if (g > f && matter[face[f][0]] == matter[face[g][0]] && through(face[f], face[g]))
            for (auto *t : {&face[f], &face[g]})
              for (int i : *t)
                in[i] = 1, place.join(i, face[f][0]);
        });
    // And the triangles around those: the line where they cross may move over their edges.
    ring = in;
    for (int f = 0; f < clothFaces; f++)
      if (auto &t = face[f]; in[t[0]] || in[t[1]] || in[t[2]])
        for (int i : t)
          ring[i] = 1, place.join(i, t[0]);
    if (std::count(ring.begin(), ring.end(), 1) == 0)
      return;
    woven.assign(c, 0);
    for (int i = 0; i < c; i++)
      if (ring[i])
        woven[i] = 1 + place.of(i);
  }

  Inside inside;             // the solids
  std::vector<double> laden; // kg/m2 behind each point where something touches it
  std::vector<double> tie; // N/m to the goal, of points that aren't held
  std::vector<int> wears; // fabric of each point, that of its first triangle
  double thin = 0;        // the thinnest fabric, m
  std::vector<double> grab; // N/m by fabric: its stiffest thread, and of a solid what a cube as large as a triangle has
  bool viscous = false;   // some fabric is damped
  double slow(int k) const { return bend.k.val[k] + (viscous ? bend.slow[k] / h : 0); } // N/m, an entry of bending with its damping
  double slippery = 1e300; // least Fabric::grip
  double smoothest() const { // of all pairs of fabrics
    double f = s.fabrics[0].friction;
    for (auto &k : s.fabrics)
      f = std::min(f, k.friction);
    for (double k : s.between)
      f = k < 0 ? f : std::min(f, k);
    return f;
  }
  const Load &load(int fabric) const { return s.loads[s.loads.size() > 1 ? fabric : 0]; }
  const Load &load(const Bag &b) const { return load(b.fabric); }
  bool pumped() const { return !bag.empty() && std::any_of(s.loads.begin(), s.loads.end(), [](auto &k) { return k.pressure != 0 || k.more != 0 || k.gas > 0; }); }
  double pressing(const Bag &b) const { return load(b).pressure + (b.closed ? load(b).more : 0); }
  bool weighed() const { return !bag.empty() && std::any_of(s.loads.begin(), s.loads.end(), [](auto &k) { return k.filling != 0; }); }
  bool filled(const Bag &b) const { return load(b).gas > 0 && b.closed && b.room > 0; }
  std::vector<V3> field;
  // What goes through each point, triangle and edge of the cloth, as Scene::ghost says it of triangles. An edge or a point
  // is in contact as long as one triangle at it is, and what has none at all, as what is inside a solid, touches nothing.
  struct { std::vector<char> point, face, edge; } lets;
  void opened() {
    lets.point.assign(c, 7);
    for (int f = 0; f < clothFaces; f++)
      for (int k : face[f])
        lets.point[k] &= s.ghost.empty() ? 0 : s.ghost[f];
    if (s.ghost.empty() && std::none_of(lets.point.begin(), lets.point.end(), [](char k) { return k; }))
      lets.point.clear();
    lets.face = s.ghost, lets.edge.clear();
    if (s.ghost.empty())
      return;
    lets.edge.assign(clothEdges, 7);
    for (int f = 0; f < clothFaces; f++)
      for (int k = 0; k < 3; k++)
        if (auto [a, b] = std::minmax(face[f][k], face[f][(k + 1) % 3]); a != b)
          lets.edge[std::lower_bound(edge.begin(), edge.begin() + clothEdges, std::array{a, b}) - edge.begin()] &= s.ghost[f];
  }
  static int bits(const std::vector<char> &of, int k) { return k < int(of.size()) ? of[k] : 0; } // a body has none
  // Whether two things go through each other: what goes through either, and a point of each. One may be a body's.
  bool passing(int bits, int i, int j) const {
    if (i >= c || j >= c)
      return bits & 2;
    int a = wears[i], b = wears[j];
    return bits & (a == b ? 1 : 4) || !s.between.empty() && rubs(a, b) < 0;
  }
  bool pointPasses(int i, int f) const { return passing(bits(lets.point, i) | bits(lets.face, f), i, face[f][0]); }
  bool edgePasses(int e, int f) const { return passing(bits(lets.edge, e) | bits(lets.edge, f), edge[e][0], edge[f][0]); }
  bool facePasses(int f, int g) const { return passing(bits(lets.face, f) | bits(lets.face, g), face[f][0], face[g][0]); }

  // Edges and trees of the cloth (0) or the bodies (1), which come after it.
  void edges(int side) {
    int from = side ? clothFaces : 0, m = (side ? int(face.size()) : clothFaces) - from;
    // Sides by their lower end, there by the upper one: that is the order of the edges.
    struct Side { int to, tri; };
    std::vector<int> start(n + 1);
    for (int t = 0; t < m; t++)
      for (int k = 0; k < 3; k++)
        if (auto [a, b] = std::minmax(face[from + t][k], face[from + t][(k + 1) % 3]); a != b)
          start[a + 1]++;
    for (int i = 0; i < n; i++)
      start[i + 1] += start[i];
    std::vector<Side> all(start[n]);
    std::vector<int> next(start.begin(), start.end() - 1), count(n);
    std::vector<double> third(m);
    for (int t = 0; t < m; t++)
      for (int k = 0; k < 3; k++) {
        if (auto [a, b] = std::minmax(face[from + t][k], face[from + t][(k + 1) % 3]); a != b)
          all[next[a]++] = {b, t};
      }
    each(m, [&](int64_t t) {
      auto &f = face[from + t];
      third[t] = norm(cross(still[f[1]] - still[f[0]], still[f[2]] - still[f[0]])) / 6;
    });
    each(n, [&](int64_t i) {
      auto a = all.begin() + start[i], b = all.begin() + start[i + 1];
      std::sort(a, b, [](Side p, Side q) { return p.to < q.to || p.to == q.to && p.tri < q.tri; });
      for (auto q = a; q != b; q++)
        count[i] += q == a || q->to != q[-1].to;
    });
    std::vector<int> at(n + 1, edge.size());
    for (int i = 0; i < n; i++)
      at[i + 1] = at[i] + count[i];
    edge.resize(at[n]), edgeArea.resize(at[n]);
    each(n, [&](int64_t i) {
      int e = at[i] - 1;
      for (int q = start[i]; q < start[i + 1]; q++) {
        if (q == start[i] || all[q].to != all[q - 1].to)
          edge[++e] = {int(i), all[q].to}, edgeArea[e] = 0;
        edgeArea[e] += third[all[q].tri];
      }
    });
  }
  void plant(int side) {
    auto mid = [&](auto &prim, int a, int b) {
      std::vector<V3> m;
      for (int i = a; i < b; i++) {
        V3 q;
        for (int k : prim[i])
          q += still[k];
        m.push_back(q * (1. / prim[i].size()));
      }
      return m;
    };
    faceTree[side].build(mid(face, side ? clothFaces : 0, side ? face.size() : clothFaces));
    edgeTree[side].build(mid(edge, side ? clothEdges : 0, side ? edge.size() : clothEdges));
  }

  // Takes over the shell's triangles, with all that depends on them. What was known of the points hung on the old ones, also where nothing has
  // moved and there are as many points as before. One that cutting made can be on no face any more: from here on that is known to everybody.
  void dress() {
    n = c + shell.of.size(), settled = {};
    face.resize(clothFaces), edge.resize(clothEdges), edgeArea.resize(clothEdges);
    still.resize(n), point.resize(n);
    for (int i = c; i < n; i++)
      still[i] = shell.at(i - c, [&](int k) { return s.rest[c + k]; }), point[i] = 0;
    std::vector<char> skin(n);
    for (auto f : shell.tri) {
      for (int &k : f)
        skin[k += c] = 1;
      face.push_back(f);
      double a = norm(cross(still[f[1]] - still[f[0]], still[f[2]] - still[f[0]])) / 6;
      for (int k : f)
        point[k] += a;
    }
    edges(1), plant(1);
    // Points that are new lie in the middle of an edge as it is now.
    int old = x.size();
    auto grow = [&](auto &q, auto between) {
      if (q.empty())
        return;
      q.resize(n);
      for (int i = old; i < n; i++) {
        auto [a, b] = shell.born[i - c - drawn];
        q[i] = between(q[c + a], q[c + b]);
      }
    };
    auto middle = [](V3 a, V3 b) { return (a + b) * .5; };
    auto both = [](char a, char b) { return char(a && b); };
    for (auto q : {&x, &v, &goal, &past.x, &past.v, &past.a})
      grow(*q, middle);
    for (auto q : {&held, &loose, &fresh, &past.touched})
      grow(*q, both);
    grow(yield, [](double a, double b) { return (a + b) / 2; });
    for (int i = old; i < n; i++)
      held[i] = !(yield[i] > 0);
    half.resize(n, s.bodyThickness / 2), mass.resize(n);
    for (int i = c; i < n && !s.layer.empty(); i++)
      half[i] = shell.at(i - c, [&](int k) { return V3{s.layer[k], 0, 0}; }).x / 2;
    grad.resize(n), d.resize(n), lure.resize(n), strength.resize(n);
    firm.assign(n - c, {}), where.assign(n, 0);
    for (int i = n - int(shell.born.size()); i < n; i++)
      if (!skin[i]) // nor does it give way to anything any more
        where[i] = 3, yield[i] = 0, held[i] = 1;
  }

  // A body may ask for much room around it. Between two sides that leave less than the cores of both, which are half of each reach and
  // don't give way, these would push the cloth into the other side. So there a cloth point heeds only the share of that room that fits,
  // at both ends of the step. Its own thickness stays. Lost at once, and back slowly, over seconds: cloth that suddenly lies
  // inside of a core finds no balance, and at four times this pace it trembles.
  std::vector<double> fit, alone; // with its neighbours, and each for itself. Empty: all of it everywhere
  std::array<double, 2> stays(int i) const { return s.away.empty() ? std::array{half[i], 1.} : s.away[wears[i]]; }
  void crowd(const std::vector<V3> &target, double dt) {
    fit.clear();
    auto asks = [&](int k) { return (s.layer.empty() ? s.bodyThickness : s.layer[k]) / 2; };
    double most = 0;
    for (int k = 0; k < drawn; k++)
      most = std::max(most, asks(k));
    if (!(most > 0))
      return alone.clear();
    const auto &from = shape.empty() ? target : shape;
    std::vector<double> own(c, 1);
    for (int i = 0; i < c && !alone.empty(); i++)
      if (auto [far, share] = stays(i); half[i] > 0 && share > 0)
        own[i] = std::min(1., alone[i] + dt / 2 * (alone[i] + far / (share * most)));
    struct Side { V3 n; double gap, asks; };
    std::vector<Box> box(shell.drawn.size());
    auto look = [&](const std::vector<V3> &now) {
      each(box.size(), [&](int64_t i) {
        box[i] = {};
        for (int k : shell.drawn[i])
          box[i].add(now[k]);
      });
      bodyTree.refit(box);
      each(c, [&](int64_t i) {
        const auto [far, share] = stays(i);
        if (!(half[i] > 0) || !(share > 0))
          return;
        const double wide = 1.1 * (far + share * most);
        std::vector<Side> side;
        Box b;
        b.add(x[i]), b.grow(wide);
        bodyTree.walk(b, [&](int f) {
          auto &t = shell.drawn[f];
          double w[3], much = 0;
          pointTriangle(x[i], now[t[0]], now[t[1]], now[t[2]], w);
          V3 a, z;
          for (int k = 0; k < 3; k++)
            a += from[t[k]] * w[k], z += now[t[k]] * w[k], much += asks(t[k]) * w[k];
          V3 u = x[i] - a; // on the side where it was before the step
          if (double l = norm(u); l > 0 && norm(x[i] - z) < wide)
            u = u * (1 / l), side.push_back({u, dot(u, x[i] - z), much});
        });
        if (side.size() < 2)
          return;
        std::sort(side.begin(), side.end(), [](auto &a, auto &b) { return a.gap < b.gap; });
        std::vector<Side> kept; // the nearest in each direction
        for (auto &a : side)
          if (std::none_of(kept.begin(), kept.end(), [&](auto &b) { return dot(a.n, b.n) > .9; }))
            kept.push_back(a);
        for (auto &a : kept)
          for (auto &b : kept)
            if (double much = share * std::max(a.asks, b.asks); &a < &b && much > 0 && dot(a.n, b.n) < -.5)
              own[i] = std::min(own[i], std::max(0., (std::max(0., a.gap + b.gap) / 1.1 - far) / much));
      });
    };
    look(from);
    if (&from != &target)
      look(target);
    if (*std::min_element(own.begin(), own.end()) == 1)
      return alone.clear();
    fit = alone = own; // a pair asks one of its corners
    for (int e = 0; e < clothEdges; e++) {
      auto [a, b] = edge[e];
      fit[a] = std::min(fit[a], own[b]), fit[b] = std::min(fit[b], own[a]);
    }
  }

  // Where body parts cut each other close to cloth, their surface has to end at
  // the crease, so it is cut finer there. `target` holds the drawn points.
  void refine(const std::vector<V3> &target, double dt) {
    if (s.body.empty())
      return;
    auto &drawnTri = shell.drawn;
    double near = 2 * row;
    std::vector<Box> box(drawnTri.size()), cb(clothFaces);
    each(box.size(), [&](int64_t i) {
      for (int k : drawnTri[i])
        box[i].add(target[k]);
    });
    each(clothFaces, [&](int64_t i) {
      for (int k : face[i])
        cb[i].add(x[k]);
    });
    plant(target.data());
    crowd(target, dt);
    faceTree[0].refit(cb);
    std::vector<char> close(box.size());
    each(box.size(), [&](int64_t i) {
      Box b = box[i];
      b.grow(near);
      faceTree[0].walk(b, [&](int) { close[i] = 1; });
    });
    bodyTree.refit(box);
    std::vector<std::vector<std::array<V3, 2>>> seams(box.size());
    std::vector<std::vector<Corner>> turns(box.size());
    each(box.size(), [&](int64_t i) {
      if (close[i])
        bodyTree.walk(box[i], [&](int g) {
          Cut k[2];
          if (g != i && cut(target.data(), drawnTri[i], drawnTri[g], k)) {
            seams[i].push_back({k[0].x, k[1].x});
            for (auto &q : k)
              if (q.v[1] >= 0) {
                auto &t = drawnTri[i];
                bool mine = std::find(t.begin(), t.end(), q.v[2]) != t.end() &&
                            std::find(t.begin(), t.end(), q.v[3]) != t.end() &&
                            std::find(t.begin(), t.end(), q.v[4]) != t.end();
                turns[i].push_back({std::minmax(q.v[0], q.v[1]), int(mine ? i : g), q.x});
              }
          }
        });
    });
    corners.clear();
    for (auto &q : turns)
      corners.insert(corners.end(), q.begin(), q.end());
    std::sort(corners.begin(), corners.end(), [](auto &a, auto &b) {
      return std::tie(a.edge, a.tri) < std::tie(b.edge, b.tri);
    });
    corners.erase(std::unique(corners.begin(), corners.end(), [](auto &a, auto &b) {
      return a.edge == b.edge && a.tri == b.tri;
    }), corners.end());
    std::vector<char> want(box.size());
    std::vector<std::array<V3, 2>> seam;
    std::vector<Box> room;
    std::vector<V3> mid;
    for (auto &all : seams)
      for (auto &q : all) {
        Box b;
        b.add(q[0]), b.add(q[1]), seam.push_back(q), room.push_back(b), mid.push_back((q[0] + q[1]) * .5);
        b.grow(near / 2);
        bodyTree.walk(b, [&](int g) { want[g] = close[g]; });
      }
    bool more = false;
    std::vector<int> anew;
    for (size_t i = 0; i < want.size(); i++)
      if (want[i] && !shell.fine[i])
        shell.fine[i] = 1, more = true, anew.push_back(i);
    std::sort(poor.begin(), poor.end());
    poor.erase(std::unique(poor.begin(), poor.end()), poor.end());
    for (int t : poor)
      if (shell.fine[t] < 4)
        shell.fine[t]++, more = true;
    poor.clear();
    std::vector<V3> rest(s.rest.begin() + c, s.rest.end());
    if (!seam.empty() && (more || seam.size() != seamed.size() || std::memcmp(seam.data(), seamed.data(), seam.size() * sizeof seam[0]))) {
      Tree tree;
      tree.build(mid), tree.refit(room);
      auto by = [&](const Tri &t, double far) {
        V3 p[3];
        Box b;
        for (int k = 0; k < 3; k++)
          b.add(p[k] = shell.at(t[k], [&](int i) { return target[i]; }));
        b.grow(far);
        bool found = false;
        tree.walk(b, [&](int i) {
          auto &[u, v] = seam[i];
          double w[4];
          for (V3 e : {u, v})
            if (!found)
              pointTriangle(e, p[0], p[1], p[2], w), found = norm(p[0] * w[0] + p[1] * w[1] + p[2] * w[2] - e) < far;
          for (int k = 0; k < 3 && !found; k++) {
            V3 a = p[k], c = p[(k + 1) % 3];
            edgeEdge(a, c, u, v, w), found = norm(a * w[0] + c * w[1] - u * w[2] - v * w[3]) < far;
          }
        });
        return found;
      };
      int asked = 0;
      auto reaches = [&](const Tri &t, double long_) {
        if (o.look && !(++asked & 1023)) // Esc is heard here, too
          o.look();
        return by(t, long_);
      };
      if (shell.cut(rest, o.fine * row, reaches, anew))
        dress(), more = true;
      seamed.swap(seam);
    }
    // Points inside a drawn triangle can move anywhere on it, so this ends.
    for (;;) {
      auto last = goal;
      settle(target);
      goal = last;
      if (stuck.empty())
        break;
      shell.halve(rest, stuck), dress(), more = true;
    }
    if (o.log && more)
      printf("  contact surface: %zu triangles for %zu\n", shell.tri.size(), s.body.size());
  }

  // The crease is straight between its corners, and those lie where a drawn edge
  // goes through a drawn triangle.
  struct Corner {
    std::pair<int, int> edge;
    int tri;
    V3 x;
  };
  std::vector<Corner> corners;
  std::vector<std::array<V3, 2>> seamed; // where the crease ran when the surface was last cut
  std::vector<int> poor; // drawn triangles with too few points for theirs
  std::vector<std::pair<int, int>> stuck; // edges across the crease, no end of which can move on to it

  // Which body points are inside another part (1), in view (0), or on the crease
  // between (2). Near a crease points are moved along the surface on to it, so
  // that no triangle is partly in view: first one to each corner of the crease,
  // then one end of every edge that still crosses it. Moves stay on the drawn
  // surface: its corners stay, points on its edges slide along them. An edge both
  // ends of which would have to leave it needs a point in between.
  struct { std::vector<V3> target, goal; std::vector<char> where; } settled; // the last answer
  void settle(const std::vector<V3> &target) {
    std::vector<V3> normal(n);
    each(n - c, [&](int64_t i) { goal[c + i] = shell.at(i, [&](int k) { return target[k]; }); });
    stuck.clear();
    for (char &k : where) // dress() knows who is on no face
      k = k == 3 ? 3 : 0;
    if (std::count(shell.fine.begin(), shell.fine.end(), 0) == int64_t(shell.fine.size()))
      return;
    if (int(settled.goal.size()) == n - c && std::equal(target.begin(), target.end(), settled.target.begin(), settled.target.end(), [](V3 a, V3 b) { return a.x == b.x && a.y == b.y && a.z == b.z; })) {
      std::copy(settled.goal.begin(), settled.goal.end(), goal.begin() + c);
      where = settled.where;
      return;
    }
    std::vector<char> here(n);
    for (size_t t = 0; t < shell.tri.size(); t++) {
      auto &f = face[clothFaces + t];
      V3 z = cross(goal[f[1]] - goal[f[0]], goal[f[2]] - goal[f[0]]);
      for (int k : f)
        normal[k] += z, here[k] |= shell.fine[shell.from[t]] > 0;
    }
    std::vector<Box> box(face.size() - clothFaces);
    each(box.size(), [&](int64_t i) {
      for (int k : face[clothFaces + i])
        box[i].add(goal[k]);
    });
    faceTree[1].refit(box);
    winding(goal);
#ifdef CARD
    if (gpu && o.card) {
      giveWinding();
      std::vector<int> ask;
      for (int i = c; i < n; i++)
        if (here[i])
          ask.push_back(i);
      askInside(ask, normal);
    } else
#endif
    each(n - c, [&](int64_t i) {
      if (here[c + i])
        where[c + i] = shut(goal[c + i], normal[c + i], 1e-3 * row);
    });
    auto &of = shell.of;
    auto kind = [&](int i) { return 3 - int(std::count(of[i].begin(), of[i].end(), -1)); };
    std::map<std::pair<int, int>, std::vector<int>> along;
    std::map<int, std::vector<int>> within;
    for (int i = 0; i < n - c; i++)
      if (here[c + i] && kind(i) == 2)
        along[std::minmax(of[i][0], of[i][1])].push_back(c + i);
    for (size_t t = 0; t < shell.tri.size(); t++)
      for (int i : shell.tri[t])
        if (here[c + i] && kind(i) == 3)
          within[shell.from[t]].push_back(c + i);
    std::vector<std::tuple<double, int, int>> close;
    std::vector<char> done(2 * corners.size());
    for (size_t k = 0; k < corners.size(); k++) {
      auto &q = corners[k];
      for (int i : {q.edge.first, q.edge.second})
        if (here[c + i] && norm(goal[c + i] - q.x) < .02 * row)
          where[c + i] = 2, done[2 * k] = 1;
      for (int side = 0; side < 2; side++) {
        std::vector<int> *near = nullptr;
        if (side) {
          if (auto a = within.find(q.tri); a != within.end())
            near = &a->second;
        } else if (auto a = along.find(q.edge); a != along.end())
          near = &a->second;
        if (near)
          for (int i : *near)
            if (double l = norm(goal[i] - q.x); l < row)
              close.push_back({l, i, int(2 * k + side)});
      }
    }
    std::sort(close.begin(), close.end());
    for (auto [l, i, k] : close)
      if (!done[k] && where[i] != 2)
        goal[i] = corners[k / 2].x, where[i] = 2, done[k] = 1;
    struct Hop { V3 to; double far = 1e300; };
    std::vector<Hop> hop(n);
    std::vector<std::pair<int, Hop>> all(edge.size() - clothEdges, {-1, {}});
    // Few edges are asked and they lie next to each other, so they are dealt out one by one.
    std::vector<int> asked;
    for (int e = 0; e < int(all.size()); e++)
      if (auto [a, b] = edge[clothEdges + e]; here[a] && here[b] && where[a] != where[b] && where[a] != 2 && where[b] != 2)
        asked.push_back(e);
    deal(asked.size(), 4, [&](int64_t k) {
      int e = asked[k];
      auto [a, b] = edge[clothEdges + e];
      auto may = [&](int i, int to) {
        auto &p = of[i - c], &q = of[to - c];
        return kind(i - c) == 3 || kind(i - c) == 2 && kind(to - c) < 3 &&
               (q[0] == p[0] || q[0] == p[1]) && (q[1] < 0 || q[1] == p[0] || q[1] == p[1]);
      };
      bool first = may(a, b), second = may(b, a);
      if (!first && !second)
        return;
      double lo = 0, hi = 1; // from a to b
      V3 z = unit(normal[a]) + unit(normal[b]);
      if (double t = meets(a, b); t >= 0)
        lo = t;
      else for (int k = 0; k < 16; k++) {
        double m = (lo + hi) / 2;
        (shut(goal[a] + (goal[b] - goal[a]) * m, z, 1e-3 * row) == where[a] ? lo : hi) = m;
      }
      V3 q = goal[a] + (goal[b] - goal[a]) * lo;
      double l = norm(goal[b] - goal[a]);
      all[e] = first && (lo < .5 || !second) ? std::pair{a, Hop{q, lo * l}}
                                             : std::pair{b, Hop{q, (1 - lo) * l}};
    });
    for (auto &[i, q] : all)
      if (i >= 0 && q.far < hop[i].far)
        hop[i] = q;
    for (int i = c; i < n; i++)
      if (hop[i].far < 1e300)
        goal[i] = hop[i].to, where[i] = 2;
    for (size_t e = clothEdges; e < edge.size(); e++)
      if (auto [a, b] = edge[e]; here[a] && here[b] && where[a] + where[b] == 1)
        stuck.push_back(std::minmax(a - c, b - c));
    // Where a corner is cut off all the same there were too few points.
    std::map<int, std::vector<std::array<int, 2>>> line; // of the crease, in each drawn triangle
    for (size_t t = 0; t < shell.tri.size(); t++)
      for (int k = 0; k < 3; k++)
        if (int a = c + shell.tri[t][k], b = c + shell.tri[t][(k + 1) % 3]; where[a] == 2 && where[b] == 2)
          line[shell.from[t]].push_back({a, b});
    std::map<std::pair<int, int>, std::vector<int>> at;
    for (size_t t = 0; t < shell.drawn.size(); t++)
      if (shell.fine[t])
        for (int k = 0; k < 3; k++)
          at[std::minmax(shell.drawn[t][k], shell.drawn[t][(k + 1) % 3])].push_back(t);
    poor.clear();
    for (size_t k = 0; k < done.size(); k++) {
      if (done[k])
        continue;
      auto &q = corners[k / 2];
      std::vector<int> in{q.tri};
      if (k % 2 == 0)
        in = at[q.edge];
      for (int t : in) {
        double far = 1e300;
        for (auto [a, b] : line[t]) {
          V3 u = goal[b] - goal[a], v = q.x - goal[a];
          double l = dot(u, u);
          far = std::min(far, norm(v - u * (l > 0 ? std::clamp(dot(u, v) / l, 0., 1.) : 0)));
        }
        if (shell.fine[t] && far > .02 * row)
          poor.push_back(t);
      }
    }
    if (stuck.empty())
      settled = {target, {goal.begin() + c, goal.end()}, where};
  }

  // How far from a to b, two points of the body, its surface is first cut by another piece of it. -1: nowhere.
  double meets(int a, int b) const {
    double t = way(a, b, goal[b] - goal[a]);
    return t < 2 ? t : -1;
  }
  bool meets(int a, V3 u) const { return way(a, a, u) < 2; }
  double way(int a, int b, V3 u) const {
    V3 p = goal[a];
    Box box;
    box.add(p), box.add(p + u);
    double first = 2;
    faceTree[1].walk(box, [&](int f) {
      auto &t = face[clothFaces + f];
      for (int k : t)
        if (k == a || k == b)
          return;
      V3 e = goal[t[1]] - goal[t[0]], g = goal[t[2]] - goal[t[0]], m = cross(u, g), o = p - goal[t[0]];
      double det = dot(e, m);
      if (std::abs(det) < 1e-9 * norm(u) * norm(cross(e, g)))
        return;
      double x = dot(o, m) / det, y = dot(u, cross(o, e)) / det, z = dot(g, cross(o, e)) / det;
      if (x >= 0 && y >= 0 && x + y <= 1 && z >= 0 && z <= 1)
        first = std::min(first, z);
    });
    return first;
  }

  // No side of the body here is a place for cloth.
  bool shut(V3 p, V3 z, double off) const {
    double l = norm(z);
    if (!(l > 0))
      return false;
    for (double side : {off / l, -off / l})
      if (std::binary_search(homes.begin(), homes.end(), int(std::lround(wind(p + z * side)))))
        return false;
    return true;
  }

  // By the drawn triangles: the surface cut finer is the same one, and has a thousand times as many where things lie on a table.
  void winding(const std::vector<V3> &at) {
    plant(at.data() + c), open(at.data() + c);
    wind.build(bodyTree, [&](int f) {
      auto &t = shell.drawn[f];
      return bare[f] ? std::array<V3, 3>{at[c + t[0]], at[c + t[0]], at[c + t[0]]} : std::array<V3, 3>{at[c + t[0]], at[c + t[1]], at[c + t[2]]};
    });
  }
  void plant(const V3 *at) {
    if (!bodyTree.node.empty())
      return;
    std::vector<V3> mid;
    for (auto &t : shell.drawn)
      mid.push_back((at[t[0]] + at[t[1]] + at[t[2]]) * (1 / 3.));
    bodyTree.build(mid);
  }
  // Which parts of the body enclose no room: a floor, a wall, a shallow bowl. Nothing is inside of them, and next to a plane
  // the winding number is a half on this side and on that. A figure with a hole at the neck still counts as closed.
  std::vector<char> bare; // by drawn triangle
  bool flat(int f) const { return bare[shell.from[f]]; } // body face f
  std::vector<int> ofBody; // by drawn point: what hangs together has one number
  void open(const V3 *at) {
    auto &tri = shell.drawn;
    if (bare.size() == tri.size())
      return;
    std::vector<int> same(drawn); // points at one place are one
    std::iota(same.begin(), same.end(), 0);
    auto less = [&](int a, int b) { return std::tie(at[a].x, at[a].y, at[a].z) < std::tie(at[b].x, at[b].y, at[b].z); };
    std::sort(same.begin(), same.end(), less);
    Sets part(drawn);
    for (size_t i = 1; i < same.size(); i++)
      if (!less(same[i - 1], same[i]))
        part.join(same[i - 1], same[i]);
    for (auto &t : tri)
      part.join(t[0], t[1]), part.join(t[0], t[2]);
    ofBody.resize(drawn);
    for (int i = 0; i < drawn; i++)
      ofBody[i] = part.of(i);
    std::map<int, std::pair<V3, double>> area;
    for (auto &t : tri) {
      V3 a = cross(at[t[1]] - at[t[0]], at[t[2]] - at[t[0]]);
      auto &[sum, all] = area[part.of(t[0])];
      sum += a, all += norm(a);
    }
    bare.resize(tri.size());
    for (size_t f = 0; f < tri.size(); f++) {
      auto &[sum, all] = area[part.of(tri[f][0])];
      bare[f] = norm(sum) > .1 * all;
    }
  }
  // Each cut takes an edge of a piece of cloth to the other side of what it goes through, so the points of the piece fall into two
  // sides. The one with less cloth goes over, but nothing that is held. Which points those are, and how much cloth.
  // None if that doesn't work out: a line that ends inside the piece leads round its end to the other side without a cut.
  using Cuts = std::map<std::array<int, 2>, std::set<int>>; // by edge, the faces it goes through
  V3 fall; // gravity, while it waits
  static std::array<int, 2> sorted(int a, int b) { return {std::min(a, b), std::max(a, b)}; }
  std::vector<int> pointsOf(const std::vector<int> &faces) const {
    std::vector<int> own;
    for (int f : faces)
      own.insert(own.end(), face[f].begin(), face[f].end());
    std::sort(own.begin(), own.end());
    own.erase(std::unique(own.begin(), own.end()), own.end());
    return own;
  }
  static int rank(const std::vector<int> &own, int i) { return std::lower_bound(own.begin(), own.end(), i) - own.begin(); }
  double lesser(const std::vector<int> &faces, const std::vector<int> &own, const Cuts &cuts, const std::vector<char> &counts, std::vector<int> &goes) const {
    const int m = own.size();
    std::vector<int> root(m), many(m, 1);
    std::iota(root.begin(), root.end(), 0);
    std::vector<char> turn(m), bad(m);
    auto of = [&](int i) {
      int odd = 0;
      while (root[i] != i)
        odd ^= turn[i], i = root[i];
      return std::pair{i, odd};
    };
    for (int f : faces)
      for (int j = 0; j < 3; j++) {
        int a = rank(own, face[f][j]), b = rank(own, face[f][(j + 1) % 3]);
        if (!counts.empty() && !(counts[a] && counts[b]))
          continue;
        auto k = cuts.find(sorted(own[a], own[b]));
        const int odd = k == cuts.end() ? 0 : k->second.size() & 1;
        auto [p, u] = of(a);
        auto [q, w] = of(b);
        if (p == q) {
          bad[p] |= u ^ w ^ odd;
          continue;
        }
        if (many[p] > many[q])
          std::swap(p, q);
        root[p] = q, turn[p] = u ^ w ^ odd, many[q] += many[p], bad[q] |= bad[p];
      }
    std::map<int, std::array<double, 2>> area, stays, sunk;
    for (int k = 0; k < m; k++) {
      auto [p, odd] = of(k);
      const int i = own[k];
      area[p][odd] += point[i], stays[p][odd] += held[i], sunk[p][odd] += point[i] * dot(x[i], fall);
    }
    double all = 0;
    std::map<int, int> less;
    for (auto &[p, a] : area)
      if (a[0] > 0 && a[1] > 0) {
        if (bad[p] || stays[p][0] > 0 && stays[p][1] > 0)
          return 1e300;
        auto &low = sunk[p];
        int k = stays[p][0] > 0 ? 1 : stays[p][1] > 0 ? 0 : a[0] > a[1];
        if (!(stays[p][0] + stays[p][1] > 0) && std::abs(a[0] - a[1]) < .02 * (a[0] + a[1]) && norm(fall) > 0) // as much here as there: the upper part stays
          k = low[1] / a[1] > low[0] / a[0];
        less[p] = k, all += a[k];
      }
    if (less.empty())
      return 1e300;
    goes.clear();
    for (int i = 0; i < m; i++) {
      auto [p, odd] = of(i);
      if (auto k = less.find(p); k != less.end() && k->second == odd)
        goes.push_back(own[i]);
    }
    return all;
  }
  // How far the points of these faces are from where some of them start, along edges.
  std::map<int, double> along(const std::vector<int> &faces, std::map<int, double> far) const {
    std::map<int, std::vector<int>> beside;
    for (int f : faces)
      for (int j = 0; j < 3; j++)
        for (int k : {1, 2})
          beside[face[f][j]].push_back(face[f][(j + k) % 3]);
    std::set<std::pair<double, int>> next;
    for (auto [i, l] : far)
      next.insert({l, i});
    while (!next.empty()) {
      auto [l, i] = *next.begin();
      next.erase(next.begin());
      if (l > far[i])
        continue;
      for (int j : beside[i])
        if (double w = l + norm(x[i] - x[j]); !far.count(j) || w < far[j])
          far[j] = w, next.insert({w, j});
    }
    return far;
  }
  // The same, and if it doesn't work out only with the points that are over or under what cuts them, not past its rim.
  template <class F> double lesser(const std::vector<int> &faces, const Cuts &cuts, const Tree &by, F corners, const std::set<std::array<int, 2>> &rim, std::vector<int> &goes) const {
    const auto own = pointsOf(faces);
    if (double a = lesser(faces, own, cuts, {}, goes); a < 1e300)
      return a;
    std::vector<char> counts(own.size(), 2);
    each(own.size(), [&](int64_t j) {
      const int i = own[j];
      double best = 1e300;
      for (int k = 0, m = by.node.size(); k < m;) {
        V3 e;
        for (int a = 0; a < 3; a++)
          e[a] = std::max({by.box[k].lo[a] - x[i][a], 0., x[i][a] - by.box[k].hi[a]});
        if (dot(e, e) > best) {
          k = by.node[k].skip;
          continue;
        }
        if (int f = by.node[k].item; f >= 0 && corners(f)) {
          const Tri &q = *corners(f);
          double w[3];
          pointTriangle(x[i], x[q[0]], x[q[1]], x[q[2]], w);
          V3 u = x[q[0]] * w[0] + x[q[1]] * w[1] + x[q[2]] * w[2] - x[i];
          bool past = false;
          for (int e = 0; e < 3; e++)
            past |= !(w[e] > 1e-9) && rim.count(sorted(q[(e + 1) % 3], q[(e + 2) % 3]));
          if (double l = dot(u, u); l < best || l == best && past)
            best = l, counts[j] = !past;
        }
        k++;
      }
    });
    return lesser(faces, own, cuts, counts, goes);
  }
  void divide(const std::vector<std::vector<int>> &hit, std::vector<V3> &exit) {
    Sets piece(c);
    for (int f = 0; f < clothFaces; f++)
      piece.join(face[f][0], face[f][1]), piece.join(face[f][0], face[f][2]);
    std::map<int, Cuts> cuts;
    for (int f = 0; f < clothFaces; f++)
      for (int g : hit[f])
        if (g >= clothFaces && flat(g - clothFaces)) {
          Cut k[2];
          cut(x.data(), face[f], face[g], k);
          for (auto &end : k)
            if (end.v[1] >= 0 && end.v[0] < c)
              cuts[piece.of(end.v[0])][sorted(end.v[0], end.v[1])].insert(g);
        }
    if (cuts.empty())
      return;
    auto corners = [&](int f) { return flat(f) ? &face[clothFaces + f] : nullptr; };
    std::map<std::array<int, 2>, int> sides;
    for (size_t f = clothFaces; f < face.size(); f++)
      if (flat(f - clothFaces))
        for (int j = 0; j < 3; j++)
          sides[sorted(face[f][j], face[f][(j + 1) % 3])]++;
    std::set<std::array<int, 2>> rim;
    for (auto &[e, k] : sides)
      if (k == 1)
        rim.insert(e);
    std::map<int, std::vector<int>> faces;
    for (int f = 0; f < clothFaces; f++)
      if (int k = piece.of(face[f][0]); cuts.count(k))
        faces[k].push_back(f);
    for (auto &[k, own] : faces) {
      std::vector<int> goes;
      if (!(lesser(own, cuts[k], faceTree[1], corners, rim, goes) < 1e300))
        continue;
      each(goes.size(), [&](int64_t j) {
        if (int i = goes[j]; half[i] > 0 && !held[i] && !(bits(lets.point, i) & 2))
          astray[i] = 1, lost[i] = beside(i, faceTree[1], corners, exit[i]);
      });
    }
  }
  // What starts too close would be thrown off, and what starts exactly on something would be on neither side of it. Skin of a
  // solid makes room by going a hair into itself, cloth by going off the body on the side it is on. Cloth that lies right on a
  // closed body goes where the rest of it is, out if there is no rest; on an open one to the side of its middle, or up.
  void unstick() {
    const bool firm = !matter.empty() && !inside.none();
    if (!firm && s.body.empty())
      return;
    constexpr double part = .6; // of the reach: the rest contact does, and in the first frame that gives no speed
    std::vector<V3> z(n), mid(c);
    std::vector<double> size(c), weighs(c);
    std::vector<char> level(n);
    Sets piece(c);
    for (int f = 0; f < clothFaces; f++)
      piece.join(face[f][0], face[f][1]), piece.join(face[f][0], face[f][2]);
    for (auto &t : face) {
      V3 a = cross(x[t[1]] - x[t[0]], x[t[2]] - x[t[0]]);
      for (int i : t)
        z[i] += a;
      if (t[0] < c)
        size[piece.of(t[0])] += dot(a, x[t[0]] - x[piece.of(t[0])]);
    }
    for (int i = 0; i < c; i++)
      mid[piece.of(i)] += x[i] * point[i], weighs[piece.of(i)] += point[i];
    if (!s.body.empty()) {
      winding(x);
      for (size_t f = clothFaces; f < face.size(); f++)
        if (flat(f - clothFaces))
          for (int i : face[f])
            level[i] = 1;
    }
    std::vector<Box> fb(face.size()), eb(edge.size());
    auto around = [&](const auto &t) {
      Box b;
      for (int i : t)
        b.add(x[i] - V3{1, 1, 1} * (part * broad(i))), b.add(x[i] + V3{1, 1, 1} * (part * broad(i)));
      return b;
    };
    each(face.size(), [&](int64_t f) { fb[f] = around(face[f]); });
    each(edge.size(), [&](int64_t e) { eb[e] = around(edge[e]); });
    faceTree[0].refit({fb.begin(), fb.begin() + clothFaces}), faceTree[1].refit({fb.begin() + clothFaces, fb.end()});
    edgeTree[0].refit({eb.begin(), eb.begin() + clothEdges}), edgeTree[1].refit({eb.begin() + clothEdges, eb.end()});
    // Cloth against cloth is no matter here, however many lie close: those walks meet solids only.
    Tree hard[2] = {faceTree[0], edgeTree[0]};
    if (firm) {
      for (int f = 0; f < clothFaces; f++)
        if (!(inside.firm(face[f][0]) > 0))
          fb[f] = {};
      for (int e = 0; e < clothEdges; e++)
        if (!(inside.firm(edge[e][0]) > 0))
          eb[e] = {};
      hard[0].refit({fb.begin(), fb.begin() + clothFaces}), hard[1].refit({eb.begin(), eb.begin() + clothEdges});
    }
    // How far each point goes; one that lies right on a body, along which normal and how far.
    struct Go { V3 to, off; double more = 0; };
    std::vector<std::map<int, Go>> found;
    auto look = [&](const Pair &p, std::map<int, Go> &out) {
      Near q = nearest(p, x.data());
      const double more = part * p.reach - q.d;
      if (!(more > 0))
        return;
      V3 off; // of the body there
      for (int j = 0; j < 4; j++)
        if (p.v[j] >= c && norm(z[p.v[j]]) > 0)
          off += unit(z[p.v[j]]) * std::abs(q.w[j]);
      for (int j = 0; j < 4; j++)
        if (int i = p.v[j]; i < c && !held[i] && q.w[j] != 0 && (norm(z[i]) > 0 || netted[i])) { // a wire and a point have no side of their own, and need none next to a body
          auto go = [&](V3 a) {
            if (V3 &to = out[i].to; norm(a) > norm(to))
              to = a;
          };
          if (inside.firm(i) > 0)
            go(unit(z[i]) * (size[piece.of(i)] > 0 ? -more : more) * (p.body ? 1 : .5));
          else if (p.body && q.d > 1e-3 * p.reach)
            go(q.n * (p.v[0] < c ? more : -more));
          else if (p.body && norm(off) > 0)
            if (auto &e = out[i]; more > e.more)
              e.more = more, e.off = unit(off);
        }
    };
    constexpr int grain = 128;
    const int64_t jobs = (n + grain - 1) / grain, all = jobs + (clothEdges + grain - 1) / grain;
    found.resize(all);
    deal(all, 1, [&](int64_t job) {
      auto &out = found[job];
      if (job < jobs)
        for (int i = job * grain; i < std::min<int64_t>(n, (job + 1) * grain); i++)
          for (int side = i < c && firm ? 0 : i < c; side < (i < c ? 2 : where[i] != 3); side++)
            (side ? faceTree[1] : i < c && !(inside.firm(i) > 0) ? hard[0] : faceTree[0]).walk(around(std::array{i}), [&](int f) {
              auto &t = face[f += side ? clothFaces : 0];
              const int bit = side || i >= c ? 2 : 1;
              if (t[0] == i || t[1] == i || t[2] == i || i < c && !side && matter[i] == matter[t[0]] || pointPasses(i, f))
                return;
              look({{i, t[0], t[1], t[2]}, false, float(bit == 2), reach(i, t[0]), 0, 0}, out);
            });
      else
        for (int64_t e = (job - jobs) * grain; e < std::min<int64_t>(clothEdges, (job - jobs + 1) * grain); e++)
          for (int side = !firm; side < 2; side++)
            (side ? edgeTree[1] : inside.firm(edge[e][0]) > 0 ? edgeTree[0] : hard[1]).walk(around(edge[e]), [&](int f) {
              auto a = edge[e], b = edge[f += side ? clothEdges : 0];
              if (!side && matter[a[0]] == matter[b[0]] || edgePasses(e, f))
                return;
              V3 u = still[a[1]] - still[a[0]], w = still[b[1]] - still[b[0]];
              look({{a[0], a[1], b[0], b[1]}, true, float(side), reach(a[0], b[0]), 0, .01 * dot(u, u) * dot(w, w)}, out);
            });
    });
    std::vector<Go> go(c);
    for (auto &k : found)
      for (auto &[i, e] : k) {
        if (norm(e.to) > norm(go[i].to))
          go[i].to = e.to;
        if (e.more > go[i].more)
          go[i].more = e.more, go[i].off = e.off;
      }
    std::vector<int> place(c); // of each piece: the winding number where most of it is that lies on nothing
    if (std::any_of(go.begin(), go.end(), [](auto &e) { return e.more > 0; })) {
      std::map<int, std::map<int, int>> votes;
      std::vector<int> w(c);
      each(c, [&](int64_t i) { w[i] = go[i].more > 0 ? 0 : std::lround(wind(x[i])); });
      for (int i = 0; i < c; i++)
        if (!(go[i].more > 0) && (norm(z[i]) > 0 || netted[i]))
          votes[piece.of(i)][w[i]]++;
      for (auto &[k, v] : votes)
        place[k] = std::max_element(v.begin(), v.end(), [](auto &a, auto &b) { return a.second < b.second; })->first;
    }
    std::vector<V3> to(c);
    each(c, [&](int64_t i) {
      auto &e = go[i];
      to[i] = e.to;
      if (!(e.more > 0))
        return;
      const int k = piece.of(i), want = place[k];
      const V3 a = x[i] + e.off * e.more, b = x[i] - e.off * e.more;
      const bool up = std::lround(wind(a)) == want, down = std::lround(wind(b)) == want;
      double side = up - down;
      if (side == 0) { // an open body has no inside
        side = dot(e.off, mid[k] * (1 / weighs[k]) - x[i]);
        if (std::abs(side) < half[i])
          side = -dot(e.off, s.gravity);
      }
      to[i] = e.off * (side < 0 ? -e.more : e.more);
    });
    for (int i = 0; i < c; i++)
      x[i] += to[i];
  }

  // Cloth may live inside a closed body, as in a drum. Each piece belongs where
  // most of it starts.
  // What a saved state belongs to: this cloth and this body.
  std::vector<int> who() const { return {c, s.bodyNumber, drawn, int(s.body.size())}; }
  void settleHome() {
    home.assign(c, 0);
    if (s.body.empty())
      return;
    std::vector<int> root(c);
    std::iota(root.begin(), root.end(), 0);
    auto find = [&](int i) {
      while (root[i] != i)
        i = root[i] = root[root[i]];
      return i;
    };
    for (auto &t : s.sheet)
      root[find(t[1])] = find(t[0]), root[find(t[2])] = find(t[0]);
    winding(x);
    std::vector<int> w(c);
    each(c, [&](int64_t i) { w[i] = std::lround(wind(x[i])); });
    std::map<int, std::map<int, int>> votes;
    for (int i = 0; i < c; i++)
      votes[find(i)][w[i]]++;
    for (int i = 0; i < c; i++) {
      int most = 0;
      for (auto [k, m] : votes[find(i)])
        if (m > most)
          most = m, home[i] = k;
    }
    sides();
  }
  void sides() {
    homes = home;
    std::sort(homes.begin(), homes.end());
    homes.erase(std::unique(homes.begin(), homes.end()), homes.end());
  }

  bool fixed(const Tri &t) const { return held[t[0]] && held[t[1]] && held[t[2]]; }
  // For each cloth face those after it that it cuts. Two that the scene holds stay as they are.
  std::vector<std::vector<int>> crossings() {
    std::vector<Box> box(face.size());
    each(face.size(), [&](int64_t i) {
      for (int k : face[i])
        box[i].add(x[k]);
    });
    faceTree[0].refit({box.begin(), box.begin() + clothFaces});
    faceTree[1].refit({box.begin() + clothFaces, box.end()});
    std::vector<std::vector<int>> hit(clothFaces);
    deal(clothFaces, 64, [&](int64_t f) {
      for (int side = 0; side < 2; side++)
        faceTree[side].walk(box[f], [&](int g) {
          g += side ? clothFaces : 0;
          Cut k[2];
          if (g > f && !(fixed(face[f]) && fixed(face[g])) && !inWeave(face[f], face[g]) && !facePasses(f, g) && cut(x.data(), face[f], face[g], k))
            hit[f].push_back(g);
        });
    });
    return hit;
  }
  // The points of what is cut and has never been free since the start.
  std::vector<char> stillCut() {
    std::vector<char> is(c);
    if (!early)
      return is;
    auto hit = crossings();
    for (int f = 0; f < clothFaces; f++)
      for (int g : hit[f])
        for (auto &t : {face[f], face[g]})
          for (int i : t)
            if (i < c)
              is[i] = 1;
    return is;
  }
  // Whether the cloth has to come out of something before all else.
  bool caught() {
    if (!look || tangled)
      return tangled;
    look = false;
    for (auto &k : crossings())
      tangled |= !k.empty();
    if (tangled || s.body.empty())
      return tangled;
    winding(x);
    for (int i = 0; i < c && !tangled; i++)
      tangled = !held[i] && !(bits(lets.point, i) & 2) && std::lround(wind(x[i])) != home[i];
    return tangled;
  }

  // Cloth on the wrong side of a closed body knows its way out.
  void strayed(const std::vector<std::vector<int>> &hit, std::vector<V3> &exit) {
    lost.assign(c, 0), astray.assign(c, 0);
    if (s.body.empty())
      return;
    winding(x);
    each(c, [&](int64_t i) {
      if (!held[i] && !(bits(lets.point, i) & 2) && std::lround(wind(x[i])) != home[i])
        astray[i] = 1, lost[i] = way(i, exit[i]);
    });
    divide(hit, exit);
  }

  // Finds the cuts at the start of a step and loosens the points around them.
  void tangles() {
    if (parting.empty() && !fresh.empty())
      fresh = loose;
    else if (!fresh.empty())
      for (int i = 0; i < n; i++)
        fresh[i] |= loose[i];
    else
      fresh.assign(n, 1); // the first step
    parting.clear();
    for (int i = 0; i < n; i++)
      fresh[i] |= i >= c || lost[i];
    loose.assign(n, 0), lost.assign(c, 0), astray.assign(c, 0);
    bool again = tangled || look;
    coming = tangled, tangled = look = false;
    lure.assign(n, {}), strength.assign(n, 0), shift.clear();
    if (!again)
      return;
    auto hit = crossings();
    std::vector<V3> exit(c);
    strayed(hit, exit);
    bury(hit, exit), swap(hit, exit);
    // Each cut draws its line tight: over how far the corners there go for that, but no further than the triangles have to go
    // to let go of each other.
    auto thick = [&](int i) { return i < c && inside.firm(i) > 0; };
    std::vector<char> core(n);
    std::vector<double> way(n);
    double left[2] = {0, 0}; // lines of cloth, ways out and lines of solids
    for (int f = 0; f < clothFaces; f++)
      for (int g : hit[f]) {
        r.cuts++;
        auto &t = face[f], &by = face[g];
        double far = std::min(sticks(t, by), sticks(by, t)) + reach(t[0], by[0]);
        for (int j = 0; j < 3; j++)
          for (int v : {t[j], by[j]})
            way[v] = std::max(way[v], far);
        Cut k[2];
        cut(x.data(), t, by, k);
        for (auto &end : k) // an edge of a solid with one end on the wrong side: it knows where it belongs
          if (int a = end.v[0], b = end.v[1], other = b < 0 ? 0 : a == t[0] || a == t[1] || a == t[2] ? by[0] : t[0]; b < 0 || !thick(t[0]) && !thick(by[0]) || astrayIn(a, other) == astrayIn(b, other))
            for (int v : end.v)
              if (v >= 0)
                core[v] |= g < clothFaces ? 1 : 2;
        V3 e = k[0].x - k[1].x;
        double l = norm(e);
        left[thick(t[0]) || thick(by[0])] += l;
        if (!(l > 0) || g >= clothFaces && (lost[t[0]] || lost[t[1]] || lost[t[2]]) || g < clothFaces && (buried(t) || buried(by)))
          continue;
        for (int i = 0; i < 10; i++) {
          auto &end = k[i / 5];
          if (int v = end.v[i % 5]; v >= 0)
            lure[v] -= end.pull(i % 5, e * (1 / l)) * ((i < 5 ? row : -row) * end.calm());
        }
      }
    for (int i = 0; i < c; i++)
      left[1] += lost[i] ? norm(exit[i] - x[i]) : 0;
    // What stretches one row of triangles by a hundredth, up to five as long as the line gets no shorter: there it is only a guess
    // where to go. A way out is known, and a solid has to be lifted as a whole, in time: more, until a fifth is gone in each step.
    haul = curve0 > 0 && left[0] > .98 * curve0 ? std::min(2 * haul, .05) : .01;
    lift = !(left[1] > 0) ? 0 : !(depth0 > 0) ? .5 : left[1] > .8 * depth0 ? std::min(2 * lift, 4.) : lift;
    curve0 = left[0], depth0 = left[1];
    if (o.log && left[0] + left[1] > 0)
      printf("  cuts %d, left %.4g m of lines, pulled with %.3g, %.4g m of ways out, with %.3g, on the wrong side %ld\n", r.cuts, left[0], haul, left[1], lift,
             std::count(lost.begin(), lost.end(), 1));
    // A solid goes the way out as a whole, as far as the ways of its points agree: the shift D with D . e = |e| for each of them, in
    // least squares. The pull only does what is left.
    shift.clear();
    std::map<int, std::pair<M3, V3>> agree;
    std::set<int> fixed;
    for (int i = 0; i < c && !matter.empty(); i++)
      if (int k = matter[i]; k && held[i])
        fixed.insert(k);
      else if (V3 e = exit[i] - x[i]; k && lost[i] && thick(i) && norm(e) > 0) {
        auto &[m, b] = agree[k];
        m += outer(e, e) * (1 / dot(e, e)), b += e;
      }
    for (auto &[k, a] : agree)
      if (M3 back; !fixed.count(k) && inverse(a.first + eye(.01 * (a.first.m[0] + a.first.m[4] + a.first.m[8])), back))
        shift[k] = back * a.second;
    each(c, [&](int64_t i) {
      V3 e = lost[i] ? exit[i] - x[i] : lure[i];
      double l = norm(e);
      strength[i] = lost[i] || l > 0 ? (lost[i] || thick(i) ? lift : haul) * (deep[i] > 0 ? deep[i] : grab[wears[i]]) : 0;
      lure[i] = x[i] + e * std::min(1., (lost[i] ? row : way[i]) / (l + 1e-30));
    });
    tangled = r.cuts > 0 || std::count(lost.begin(), lost.end(), 1), early &= tangled;
    if (tangled)
      for (auto &t : face)
        for (int i : t)
          for (int j : t)
            loose[i] |= core[j];
  }

  // How far a triangle that cuts another sticks out on the shorter side of it.
  double sticks(const Tri &t, const Tri &by) const {
    V3 z = cross(x[by[1]] - x[by[0]], x[by[2]] - x[by[0]]);
    double up = 0, down = 0, l = norm(z);
    for (int i : t) {
      double s = l > 0 ? dot(z, x[i] - x[by[0]]) / l : 0;
      up = std::max(up, s), down = std::max(down, -s);
    }
    return std::min(up, down);
  }

  // Solids are full: is something wholly in one, where no skin cuts another?
  bool swallowed() {
    if (matter.empty() || inside.none())
      return false;
    Sets piece(c);
    std::map<int, std::vector<int>> skin; // solid: its faces, with the walls of its hollows. Not those of a net that it hangs in
    std::map<int, Box> box;               // all pieces by one of their points
    std::map<int, std::map<std::array<int, 2>, int>> some; // of each a point of every kind, by what goes through it
    std::map<int, char> loose;            // whether the scene leaves it any freedom
    for (int f = 0; f < clothFaces; f++)
      piece.join(face[f][0], face[f][1]), piece.join(face[f][0], face[f][2]);
    for (int f = 0; f < clothFaces; f++) {
      int k = piece.of(face[f][0]);
      if (inside.firm(face[f][0]) > 0)
        skin[matter[face[f][0]]].push_back(f);
      for (int i : face[f])
        box[k].add(x[i]), loose[k] |= !held[i], some[k].insert({{bits(lets.point, i), wears[i]}, i});
    }
    for (auto &[solid, faces] : skin) {
      Box room;
      bool free = false;
      for (int f : faces)
        for (int i : face[f])
          room.add(x[i]), free |= !held[i];
      const int k = face[faces[0]][0];
      std::vector<int> in;
      for (auto &[j, b] : box)
        if (matter[j] != solid && (loose[j] || free) && room.holds(b.lo) && room.holds(b.hi))
          for (auto &[kind, i] : some[j])
            if (!passing(kind[0] | bits(lets.point, k), i, k)) {
              in.push_back(i);
              break;
            }
      if (in.empty())
        continue;
      std::vector<V3> mid;
      std::vector<Box> leaf(faces.size());
      for (size_t f = 0; f < faces.size(); f++) {
        auto &t = face[faces[f]];
        mid.push_back((x[t[0]] + x[t[1]] + x[t[2]]) * (1 / 3.));
        for (int i : t)
          leaf[f].add(x[i]);
      }
      Tree tree;
      tree.build(mid), tree.refit(leaf);
      Winding around;
      around.build(tree, [&](int i) { auto &t = face[faces[i]]; return std::array<V3, 3>{x[t[0]], x[t[1]], x[t[2]]}; });
      if (std::any_of(in.begin(), in.end(), [&](int j) { return std::abs(around(x[j])) > .5; })) {
        std::set<int> cut; // what is partly in it comes out
        auto hit = crossings();
        for (int f = 0; f < clothFaces; f++)
          for (int g : hit[f])
            if (g < clothFaces)
              cut.insert(piece.of(face[f][0])), cut.insert(piece.of(face[g][0]));
        for (int j : in)
          if (!cut.count(piece.of(j)) && std::abs(around(x[j])) > .5)
            return true;
      }
    }
    return false;
  }
  // Solids that something cuts. What is in one of them goes to the nearest place next to its skin and takes along what it
  // belongs to, and the solid does the same, so each goes half of the way.
  std::vector<int> engulfed; // the solid that a point is in, 0: none
  std::vector<double> deep; // N/m that a point in a solid is pulled out with at full haul, below 0: it is held. 0: in none
  bool buried(const Tri &t) const { return deep[t[0]] || deep[t[1]] || deep[t[2]]; }
  void bury(const std::vector<std::vector<int>> &hit, std::vector<V3> &exit) {
    deep.assign(c, 0), engulfed.assign(c, 0);
    std::map<int, std::set<int>> with; // solid: what cuts it
    for (int f = 0; f < clothFaces && !matter.empty(); f++)
      for (int g : hit[f])
        if (g < clothFaces)
          for (auto [a, b] : {std::pair{face[f][0], face[g][0]}, {face[g][0], face[f][0]}})
            if (inside.firm(a) > 0 && matter[a] != matter[b])
              with[matter[a]].insert(matter[b]);
    for (auto &[solid, others] : with) {
      std::vector<int> skin;
      std::vector<V3> mid;
      std::vector<Box> box;
      for (int f = 0; f < clothFaces; f++)
        if (matter[face[f][0]] == solid && inside.firm(face[f][0]) > 0) {
          skin.push_back(f), mid.push_back({}), box.push_back({});
          for (int k : face[f])
            mid.back() += x[k] * (1 / 3.), box.back().add(x[k]);
        }
      Tree tree;
      tree.build(mid), tree.refit(box);
      Winding around;
      around.build(tree, [&](int i) { auto &t = face[skin[i]]; return std::array<V3, 3>{x[t[0]], x[t[1]], x[t[2]]}; });
      double firm = grab[wears[face[skin[0]][0]]];
      each(c, [&](int64_t i) {
        if (!(half[i] > 0) || matter[i] == solid || !others.count(matter[i]) || passing(bits(lets.point, i), i, face[skin[0]][0]) || !tree.box[0].holds(x[i]) || std::abs(around(x[i])) < .5)
          return;
        V3 out;
        if (!beside(int(i), tree, [&](int f) { return &face[skin[f]]; }, out) || lost[i] && norm(out - x[i]) < norm(exit[i] - x[i]))
          return;
        engulfed[i] = solid, deep[i] = held[i] ? -1 : matter[i] ? std::min(firm, grab[wears[i]]) : firm, lost[i] = !held[i], exit[i] = (x[i] + out) * .5;
      });
    }
  }

  // Two cloths that start through each other along a line from rim to rim: the line has no way to get shorter. As at a floor the
  // part with less cloth goes over to the other side, of the one or of the other, whichever is less.
  std::vector<int> whose; // which solid, net or cloth a point is of
  bool early = false;     // still what the scene began with
  void swap(const std::vector<std::vector<int>> &hit, std::vector<V3> &exit) {
    if (!early)
      return;
    if (whose.empty()) {
      Sets piece(c);
      for (int f = 0; f < clothFaces; f++)
        piece.join(face[f][0], face[f][1]), piece.join(face[f][0], face[f][2]);
      whose.resize(c);
      for (int i = 0; i < c; i++)
        whose[i] = !matter.empty() && matter[i] ? matter[i] : 1 + piece.of(i);
    }
    auto thin = [&](int i) { return i < c && (matter.empty() || !matter[i]); };
    std::map<std::array<int, 2>, Cuts> cuts; // of the first by the second
    std::map<std::array<int, 2>, std::map<int, double>> both; // two cloths, and how far the corners of what is cut are from the cuts
    for (int f = 0; f < clothFaces; f++)
      for (int g : hit[f])
        if (int a = face[f][0], b = face[g][0]; g < clothFaces && thin(a) && thin(b) && whose[a] != whose[b]) {
          Cut k[2];
          cut(x.data(), face[f], face[g], k);
          auto &from = both[sorted(whose[a], whose[b])];
          for (auto &t : {face[f], face[g]})
            for (int i : t)
              for (auto &end : k)
                if (double l = norm(end.x - x[i]); !from.count(i) || l < from[i])
                  from[i] = l;
          for (auto &end : k)
            if (end.v[1] >= 0) {
              const int one = whose[end.v[0]];
              cuts[{one, one == whose[a] ? whose[b] : whose[a]}][sorted(end.v[0], end.v[1])].insert(one == whose[a] ? g : f);
            }
        }
    struct Side { std::vector<int> faces; std::set<std::array<int, 2>> rim; Tree tree; };
    std::map<int, Side> sheets;
    for (auto &[two, from] : both)
      for (int k : two)
        sheets[k];
    for (int f = 0; f < clothFaces && !both.empty(); f++)
      if (auto at = sheets.find(whose[face[f][0]]); at != sheets.end() && (bits(lets.face, f) & 5) != 5) // or no cloth touches it
        at->second.faces.push_back(f);
    for (auto &[k, q] : sheets) {
      std::vector<V3> mid;
      std::vector<Box> box;
      for (int f : q.faces) {
        mid.push_back({}), box.push_back({});
        for (int j = 0; j < 3; j++) {
          mid.back() += x[face[f][j]] * (1 / 3.), box.back().add(x[face[f][j]]);
          if (auto e = sorted(face[f][j], face[f][(j + 1) % 3]); !q.rim.insert(e).second)
            q.rim.erase(e);
        }
      }
      q.tree.build(mid), q.tree.refit(box);
    }
    for (auto &[two, from] : both) {
      double least = 1e300;
      std::vector<int> goes;
      int over = 0;
      for (auto [one, other] : {std::pair{two[0], two[1]}, {two[1], two[0]}}) {
        std::vector<int> some;
        auto &by = sheets[other];
        if (double a = lesser(sheets[one].faces, cuts[{one, other}], by.tree, [&](int f) { return &face[by.faces[f]]; }, by.rim, some); a < least)
          least = a, over = other, goes = some;
      }
      if (goes.empty())
        continue;
      // Over the part of the other that it went through, not another layer of it: that lies no further from the cuts, along the
      // cloth, than the point itself does. Both ways go along edges, which are up to half as long again as the straight one.
      auto &by = sheets[over];
      std::map<int, double> starts[2];
      for (auto [i, l] : from)
        starts[whose[i] == over][i] = l;
      const auto here = along(sheets[over == two[0] ? two[1] : two[0]].faces, starts[0]), there = along(by.faces, starts[1]);
      each(goes.size(), [&](int64_t k) {
        V3 out;
        auto close = [&, most = 2 * here.at(goes[k])](int f) {
          const Tri &t = face[by.faces[f]];
          if (pointPasses(goes[k], by.faces[f]))
            return (const Tri *)nullptr;
          double least = 1e300, size = 0;
          for (int j = 0; j < 3; j++) {
            size = std::max(size, norm(x[t[j]] - x[t[(j + 1) % 3]]));
            if (auto at = there.find(t[j]); at != there.end())
              least = std::min(least, at->second);
          }
          return least <= most + size ? &t : nullptr;
        };
        if (int i = goes[k]; half[i] > 0 && beside(i, by.tree, close, out) && !(lost[i] && norm(out - x[i]) > norm(exit[i] - x[i])))
          engulfed[i] = over, deep[i] = grab[wears[i]], lost[i] = 1, exit[i] = out;
      });
    }
  }

  // The nearest place next to the body, on the side where cloth point i belongs.
  // None while another part of the body is there: caught between two parts, it
  // waits until they let go.
  bool way(int i, V3 &out) const {
    return beside(i, faceTree[1], [&](int f) { return flat(f) ? nullptr : &face[clothFaces + f]; }, out) && std::lround(wind(out)) == home[i];
  }
  template <class F> bool beside(int i, const Tree &t, F corners, V3 &out) const {
    V3 p = x[i];
    double best = 1e300;
    for (int k = 0, m = t.node.size(); k < m;) {
      V3 e;
      for (int a = 0; a < 3; a++)
        e[a] = std::max({t.box[k].lo[a] - p[a], 0., p[a] - t.box[k].hi[a]});
      if (dot(e, e) >= best) {
        k = t.node[k].skip;
        continue;
      }
      if (int f = t.node[k].item; f >= 0 && corners(f)) {
        const Tri &q = *corners(f);
        double w[3];
        pointTriangle(p, x[q[0]], x[q[1]], x[q[2]], w);
        V3 at = x[q[0]] * w[0] + x[q[1]] * w[1] + x[q[2]] * w[2], u = at - p;
        double l = dot(u, u);
        if (l < best && l > 0)
          best = l, out = at + u * ((reach(i, q[0]) * w[0] + reach(i, q[1]) * w[1] + reach(i, q[2]) * w[2]) / sqrt(l));
      }
      k++;
    }
    return best < 1e300;
  }

  // Is point i on the wrong side of what the other point belongs to?
  bool astrayIn(int i, int other) const { return i < c && (other >= c ? astray[i] : engulfed[i] && engulfed[i] == (whose.empty() ? matter[other] : whose[other])); }
  bool passes(const Pair &p) const {
    for (int i = 0, m = p.edges ? 2 : 1; i < m; i++)
      for (int j = m; j < 4; j++)
        if (astrayIn(p.v[i], p.v[j]) || astrayIn(p.v[j], p.v[i]))
          return true;
    return false;
  }
  // Does the cloth face the body from the side where it doesn't belong?
  bool wrong(const Pair &p, const std::vector<V3> &x) const {
    Near q = nearest(p, x.data());
    int k = p.edges ? 2 : p.v[0] >= c ? 0 : 1, m = p.edges ? 2 : k ? 3 : 1;
    V3 a;
    for (int j = k; j < k + m; j++)
      a += x[p.v[j]] * std::abs(q.w[j]);
    V3 out = q.n * (k ? 1 : -1); // from the body to the cloth
    return std::lround(wind(a + out * std::min(p.reach, q.d))) != home[p.v[k ? 0 : 1]];
  }

  static void list(Csr &m, const std::vector<std::vector<int>> &a) {
    m.start.assign(1, 0);
    m.col.clear();
    for (auto &q : a) {
      m.col.insert(m.col.end(), q.begin(), q.end());
      m.start.push_back(m.col.size());
    }
  }

  void pattern() {
    std::vector<std::map<int, std::vector<int>>> row(c);
    for (size_t t = 0; t < el.size(); t++)
      for (int i = 0; i < 3; i++)
        for (int j = 0; j < 3; j++)
          row[s.sheet[t][i]][s.sheet[t][j]].push_back(t * 16 + i * 4 + j);
    for (int i = 0; i < c; i++) // also without a triangle it has its own block
      row[i][i], inside.partners(i, [&](int j) { row[i][j]; });
    // Who is next to whom in a net. Its struts lie among the contacts, so these blocks stay empty.
    if (s.net) {
      auto both = [&](int a, int b) {
        if (netted[a] && netted[b])
          row[a][b], row[b][a];
      };
      for (int i = 0; i < c; i++)
        both(i, i);
      for (size_t t = el.size(); t < el.size() + s.net; t++)
        for (int i : s.sheet[t])
          for (int j : s.sheet[t])
            both(i, j);
      for (auto &k : s.struts)
        both(k.a, k.b);
    }
    mesh.start.push_back(0);
    std::vector<std::vector<int>> in;
    for (auto &q : row) {
      for (auto &[j, a] : q)
        mesh.col.push_back(j), in.push_back(a);
      mesh.start.push_back(mesh.col.size());
    }
    list(entry, in);
    block.resize(mesh.col.size());
  }

  // How close two points come. From a body each fabric may have a distance of its own.
  double reach(int a, int b) const {
    if (s.away.empty() && fit.empty() || (a < c) == (b < c))
      return half[a] + half[b];
    const int i = std::min(a, b);
    auto [far, share] = stays(i);
    return far + share * (fit.empty() ? 1 : fit[i]) * half[std::max(a, b)];
  }
  double extra(int i) const { return s.away.empty() || i >= c || !(half[i] > 0) ? 0 : std::max(0., s.away[wears[i]][0] - half[i]); } // how much further from bodies than from cloth, at most
  double broad(int i) const { return half[i] + extra(i); }
  // How far things keep from each other: each point from cloth, and from bodies by itself and by its share of theirs. Then bodies' own.
  struct Kept {
    std::vector<std::array<float, 3>> cloth;
    std::vector<float> body;
    // Whether anything keeps more than a tenth further than it did there, for the same points. What lies on something is too close
    // to it then. Less is within what a contact gives way by when it is pressed, and comes with each frame if a setting is keyed.
    bool closer(const Kept &was) const {
      const float much = 1.1f;
      std::set<std::array<float, 4>> pairs;
      for (size_t i = 0; i < cloth.size(); i++) {
        if (cloth[i][0] > much * was.cloth[i][0])
          return true;
        pairs.insert({cloth[i][1], cloth[i][2], was.cloth[i][1], was.cloth[i][2]});
      }
      for (auto [far, share, far0, share0] : pairs)
        for (size_t k = 0; k < body.size(); k++)
          if (far + share * body[k] > much * (far0 + share0 * was.body[k]))
            return true;
      return false;
    }
  };
  Kept kept() const {
    Kept all;
    for (int i = 0; i < c; i++) {
      auto [far, share] = s.away.empty() || !(half[i] > 0) ? std::array{half[i], 1.} : s.away[wears[i]];
      all.cloth.push_back({float(half[i]), float(far), float(share)});
    }
    for (int k = 0; k < drawn; k++)
      all.body.push_back(float(s.layer.empty() ? s.bodyThickness : s.layer[k]) / 2);
    return all;
  }

  // Every pair that can come within reach while points stay in their rooms.
  void search(const std::vector<V3> &from, const std::vector<V3> &to) {
    looks++;
    double t0 = now();
    r.searches++;
    room.resize(n);
    std::vector<Box> wide(n);
    each(n, [&](int64_t i) {
      Box b;
      b.add(from[i]), b.add(to[i]);
      if (!held[i])
        b.grow(half[i] + .05 * norm(to[i] - from[i]));
      room[i] = b;
      b.grow(half[i]);
      wide[i] = b;
    });
    // What cloth keeps from bodies beyond that counts only between the two, else a stack of it would be all neighbours.
    double most = 0;
    for (int i = 0; i < c && !s.away.empty(); i++)
      most = std::max(most, extra(i));
    auto grown = [](Box b, double by) { return b.grow(by), b; };
    std::vector<Box> fb(face.size()), eb(edge.size());
    each(face.size(), [&](int64_t i) {
      for (int k : face[i])
        fb[i].add(wide[k]);
    });
    each(edge.size(), [&](int64_t i) {
      for (int k : edge[i])
        eb[i].add(wide[k]);
    });
    auto sub = [](std::vector<Box> &a, int i, int j) {
      return std::vector<Box>(a.begin() + i, a.begin() + j);
    };
    faceTree[0].refit(sub(fb, 0, clothFaces));
    faceTree[1].refit(sub(fb, clothFaces, fb.size()));
    edgeTree[0].refit(sub(eb, 0, clothEdges));
    edgeTree[1].refit(sub(eb, clothEdges, eb.size()));
    // In blocks, joined in order.
    constexpr int grain = 128;
    int64_t jobs = (n + grain - 1) / grain, more = (edge.size() + grain - 1) / grain;
    std::vector<std::vector<Pair>> found(jobs + more);
    deal(jobs + more, 1, [&](int64_t job) {
      auto &out = found[job];
      if (job < jobs)
        for (int i = job * grain; i < std::min<int64_t>(n, (job + 1) * grain); i++)
          for (int side = 0; side < (i < c ? 2 : where[i] != 3); side++)
            faceTree[side].walk(grown(wide[i], i >= c ? most : side ? extra(i) : 0), [&](int f) {
              f += side ? clothFaces : 0;
              auto &t = face[f];
              if (t[0] == i || t[1] == i || t[2] == i ||
                  loose[i] & loose[t[0]] & loose[t[1]] & loose[t[2]] & (side || i >= c ? 2 : 1) ||
                  held[i] && held[t[0]] && held[t[1]] && held[t[2]] ||
                  pointPasses(i, f))
                return;
              Pair p{{i, t[0], t[1], t[2]}, false, float(side || i >= c),
                     reach(i, t[0]), 0, 0};
              double fa = point[t[0]] + point[t[1]] + point[t[2]];
              // Against a body the cloth's share counts, however fine the body is.
              // By the body's a sliver of it would hold up nothing.
              p.area = side ? point[i] : i >= c ? fa / 3 : point[i] / 2;
              settle(p, out);
            });
      else
        for (int64_t e = (job - jobs) * grain;
             e < std::min<int64_t>(clothEdges, (job - jobs + 1) * grain); e++)
          for (int side = 0; side < 2; side++)
            edgeTree[side].walk(grown(eb[e], side ? std::max(extra(edge[e][0]), extra(edge[e][1])) : 0), [&](int f) {
              f += side ? clothEdges : 0;
              auto a = edge[e], b = edge[f];
              if (!side && f <= e || a[0] == b[0] || a[0] == b[1] ||
                  a[1] == b[0] || a[1] == b[1] ||
                  loose[a[0]] & loose[a[1]] & loose[b[0]] & loose[b[1]] & (side ? 2 : 1) ||
                  held[a[0]] && held[a[1]] && held[b[0]] && held[b[1]] ||
                  edgePasses(e, f))
                return;
              V3 u = still[a[1]] - still[a[0]], w = still[b[1]] - still[b[0]];
              Pair p{{a[0], a[1], b[0], b[1]}, true, float(side),
                     reach(a[0], b[0]),
                     side ? edgeArea[e] : (edgeArea[e] + edgeArea[f]) / 4,
                     .01 * dot(u, u) * dot(w, w)};
              settle(p, out);
            });
    });
    pair.clear();
    for (auto &f : found)
      pair.insert(pair.end(), f.begin(), f.end());
    // On the wrong side of a body cloth doesn't feel it until it is out.
    if (tangled) {
      std::vector<char> no(pair.size());
      each(pair.size(), [&](int64_t i) { no[i] = passes(pair[i]) || pair[i].body && wrong(pair[i], x); });
      size_t k = 0;
      for (size_t i = 0; i < pair.size(); i++)
        if (!no[i])
          pair[k++] = pair[i];
      pair.resize(k);
    }
    each(pair.size(), [&](int64_t i) {
      auto &p = pair[i];
      double d = nearest(p, x0.data()).d;
      // What was never pressed stays above the core. What starts closer has a
      // smaller one until it has come out.
      // None if it was on the wrong side of a body: it comes out as close as may be.
      // One that only comes out during the step is closer now than it was then.
      double least = std::min(d, nearest(p, x.data()).d);
      p.core = tangled && p.body && wrong(p, x0) ? 0 : .5 * (least > .5 * p.reach ? p.reach : least);
      p.from = std::min(1., p.gap(d));
      land(p);
    });
    apart();
    r.pairs = pair.size();
    r.tSearch += now() - t0;
  }

  // Are both sides of a pair next to each other, or joined by a way along the
  // cloth of a few thicknesses? Skin of one solid is: it hangs on the same matter.
  // Round: what a way from one side leads to. The next pair from there may want it again.
  struct Round {
    std::vector<int> seen; // by point, 2 now: next to a way, 2 now + 1: on one
    std::vector<std::pair<int, double>> way;
    int now = 0, a = -1, b = -1;
    double reach = 0;
  };
  bool joined(const Pair &p, Round &r) const {
    if (int k = matter.empty() ? 0 : matter[p.v[0]]; k && k == matter[p.v[3]])
      return true;
    int m = p.edges ? 2 : 1, b = p.edges ? p.v[1] : -1;
    if (r.a != p.v[0] || r.b != b || r.reach != p.reach) {
      r.a = p.v[0], r.b = b, r.reach = p.reach, r.now++, r.seen.resize(c), r.way.clear();
      for (int j = 0; j < m; j++)
        r.way.push_back({p.v[j], 0}), r.seen[p.v[j]] = 2 * r.now + 1;
      for (size_t e = 0; e < r.way.size(); e++) {
        auto [i, l] = r.way[e];
        auto &by = ring.start[i] < ring.start[i + 1] ? ring : mesh;
        for (int k = by.start[i]; k < by.start[i + 1]; k++) {
          int j = by.col[k];
          if (r.seen[j] == 2 * r.now + 1)
            continue;
          r.seen[j] = 2 * r.now;
          if (double far = l + norm(still[j] - still[i]); far < 3 * p.reach)
            r.way.push_back({j, far}), r.seen[j]++;
        }
      }
    }
    return std::any_of(p.v + m, p.v + 4, [&](int j) { return r.seen[j] >= 2 * r.now; });
  }

  // Neighbours in a sheet that are closer than its thickness at rest keep their
  // rest distance instead. Layers that are drawn so close do not, nor do the two
  // sides of a cut, which lie on each other at rest.
  bool crowded(const Pair &p, double d, Round &r) const { return .8 * d < p.reach && d > drawnOn * p.reach && joined(p, r); }
  // The two sides of a cut, where they were one.
  bool torn(const Pair &p, double d) const {
    if (s.twin.empty() || d > drawnOn * p.reach)
      return false;
    int m = p.edges ? 2 : 1;
    for (int i = 0; i < m; i++)
      for (int j = m; j < 4; j++)
        if (s.twin[p.v[i]] == s.twin[p.v[j]])
          return true;
    return false;
  }
  void settle(Pair &p, std::vector<Pair> &out) const {
    p.push = grasp(p);
    if (!p.body) {
      const Near rest = nearest(p, still.data());
      const double d = rest.d;
      if (letGo(p, rest))
        return;
      static thread_local Round round;
      round.a = -1;
      if (crowded(p, d, round))
        p.reach = .8 * d;
      else if (torn(p, d)) // no wider than they have come apart: they were one, and nothing presses between them
        p.reach *= std::clamp(.8 * std::min(nearest(p, x0.data()).d, nearest(p, x.data()).d) / p.reach, .8 * ajar, 1.);
      if (!(p.reach > 0))
        return;
    }
    out.push_back(p);
  }

  void measure(const std::vector<V3> &at) {
    double t0 = now();
    near.resize(pair.size());
    each(pair.size(), [&](int64_t i) { near[i] = nearest(pair[i], at.data()); });
    r.tNear += now() - t0;
  }

  // Edge pairs fade out as they become parallel, where their closest points
  // are not unique. Value and gradient with respect to the first edge.
  static double fade(const Pair &p, const V3 *x, V3 &ga, V3 &gb) {
    ga = gb = {};
    if (!p.edges)
      return 1;
    V3 a = x[p.v[1]] - x[p.v[0]], b = x[p.v[3]] - x[p.v[2]], z = cross(a, b);
    double u = dot(z, z) / p.blunt;
    if (u >= 1)
      return 1;
    double k = 2 * (2 - 2 * u) / p.blunt;
    ga = cross(b, z) * k, gb = cross(z, a) * k;
    return u * (2 - u);
  }

  // The length of a thread that is crushed to nothing has no slope there, and in a
  // patch that is pulled the point of that cone holds it for ever. So it counts as
  // at least 3 % long. In plain cloth that changes the stiffness by 1 in 2000.
  static constexpr double least = .03;
  static double lengthen(V3 w) { return sqrt(dot(w, w) + least * least); }
  static inline const double whole = sqrt(1 + least * least);
  void strain(const std::vector<V3> &x, int t, V3 *f, double *q) const {
    auto &e = el[t];
    f[0] = f[1] = {};
    for (int k = 0; k < 3; k++) {
      f[0] += x[s.sheet[t][k]] * e.b[k][0];
      f[1] += x[s.sheet[t][k]] * e.b[k][1];
    }
    q[0] = lengthen(f[0]) - whole, q[1] = lengthen(f[1]) - whole, q[2] = dot(f[0], f[1]);
  }

  static double slide(double u, double e) { // smoothed |u|
    return u >= e ? u : u * u / e - u * u * u / (3 * e * e) + e / 3;
  }

  static double gap(const Rub &p, const std::vector<V3> &x) {
    double g = 0;
    for (int j = 0; j < 4; j++)
      g += p.w[j] * dot(p.n, x[p.v[j]]);
    return g;
  }
  // Held cloth that gives way does it by the same law (pins), here as a spring that is as firm as it is where the point lies.
  static constexpr double GRIP = 3e4; // N/m2
  double tied(int i) const {
    return tie[i] + (yield[i] > 0 ? yield[i] * (1 / sqrt(dot(x[i] - goal[i], x[i] - goal[i]) + start * start) + 1 / depth) : 0);
  }

  double energy(const std::vector<V3> &x) {
    average(x);
    double e = sum(c, [&](int64_t i) {
      V3 a = x[i] - y[i];
      double q = held[i] ? 0 : mass[i] * inert[i] * dot(a, a) / 2;
      V3 b, w;
      for (int k = bend.k.start[i]; k < bend.k.start[i + 1]; k++) {
        b += x[bend.k.col[k]] * bend.k.val[k];
        if (viscous)
          w += (x[bend.k.col[k]] - x0[bend.k.col[k]]) * bend.slow[k];
      }
      a = x[i] - lure[i];
      if (s.air > 0) {
        V3 u = x[i] - blown[i];
        q += dot(u, breeze[i] * u) / 2;
      }
      if (!thrust.empty())
        q -= dot(thrust[i], x[i] - x0[i]);
      if (tie[i] > 0)
        q += tie[i] / 2 * dot(x[i] - goal[i], x[i] - goal[i]);
      if (double k = calmed(i)) {
        V3 u = x[i] - goal[i] - (x0[i] - was[i]);
        q += k / 2 * dot(u, u);
      }
      if (yield[i] > 0)
        q += flesh(i, x);
      return q + strength[i] * dot(a, a) / 2 + .5 * dot(x[i], b) + .5 / h * dot(x[i] - x0[i], w);
    });
    if (pumped())
      e += air(x);
    if (weighed())
      e += weigh(x);
    e += sum(n - c, [&](int64_t i) { return yield[c + i] > 0 ? flesh(c + i, x) : 0; });
    e += sum(el.size(), [&](int64_t t) {
      V3 f[2];
      double q[3];
      auto &m = el[t];
      strain(x, t, f, q);
      double k[3] = {m.own[0], m.own[1], m.shear}, s = 0;
      for (int j = 0; j < 3; j++) {
        double g = q[j] - before[3 * t + j];
        s += k[j] * (q[j] * q[j] + m.damp / h * g * g);
      }
      return s * m.area / 2;
    });
    e += sum(c, [&](int64_t i) {
      double s = 0;
      for (int a = 0; a < 2; a++) {
        s += 2 * work[i][a];
      }
      return s * patch[i].area / 6;
    });
    if (!inside.none())
      e += inside.energy(x, x0, h);
    e += sum(bend.curved.size(), [&](int64_t i) {
      V3 k[9], w[9];
      curve(i, x, k, w);
      double s = 0;
      for (int j = 0; j < 9; j++)
        s += dot(w[j], w[j]) / 2 - dot(k[j], w[j]);
      return s;
    });
    std::vector<Near> &q = trial;
    q.resize(pair.size());
    e += sum(pair.size(), [&](int64_t i) {
      auto &p = pair[i];
      q[i] = nearest(p, x.data());
      if (q[i].d >= p.reach)
        return 0.;
      V3 a, b;
      double u = p.gap(q[i].d);
      return fade(p, x.data(), a, b) * p.area * p.push * p.layer() *
             (barrier(u) + soften(p) * brake(u, p.from));
    });
    e += sum(seam.size(), [&](int64_t i) {
      auto &k = seam[i];
      return k.pull(norm(x[k.a] - x[k.b]), hold(k))[0];
    });
    e += sum(s.struts.size(), [&](int64_t i) {
      auto &k = s.struts[i];
      double l = norm(x[k.a] - x[k.b]), z = l - k.length, u = k.damping > 0 ? l - norm(x0[k.a] - x0[k.b]) : 0;
      return (z > 0 ? k.pull : k.push) * z * z / 2 + k.damping / h * u * u / 2;
    });
    e += sum(rub.size(), [&](int64_t i) {
      auto &p = rub[i];
      V3 u = given(p);
      double z = p.soak(gap(p, x));
      return p.force * slide(norm(u), o.slip * h) + p.brake / h * z * z / 2;
    });
    return e;
  }
  std::vector<Near> trial;
  double calmed(int i) const { return !s.calm.empty() && tie[i] > 0 && !held[i] ? s.calm[i] / h : 0; } // N/m
  // The brake's strength against the spring's.
  double soften(const Pair &p) const {
    int k = p.v[0] < c ? p.v[0] : p.v[1];
    return 2 * sqrt(laden[k] / (p.body ? 1 : 2) * p.layer() / p.push) / h;
  }

  // Curvature vectors of a curved triangle now, and its rest curvature turned
  // with the triangle.
  void curve(int i, const std::vector<V3> &x, V3 *k, V3 *w) const {
    auto &b = bend.curved[i];
    auto &t = s.sheet[b.tri];
    V3 p[3] = {x[t[0]], x[t[1]], x[t[2]]}, e1, e2, nn;
    frame(p, e1, e2, nn);
    int m = b.id.size();
    for (int j = 0; j < 9; j++) {
      k[j] = {};
      for (int q = 0; q < m; q++)
        k[j] += (x[b.id[q]] - p[0]) * b.row[j * m + q];
      w[j] = e1 * b.rest[j].x + e2 * b.rest[j].y + nn * b.rest[j].z;
    }
  }

  std::vector<V3> curvedForce;
  void curvedGradient() {
    if (bend.curved.empty())
      return;
    curvedForce.resize(bend.from.back());
    each(bend.curved.size(), [&](int64_t i) {
      auto &b = bend.curved[i];
      V3 k[9], w[9], torque;
      curve(i, x, k, w);
      V3 *f = &curvedForce[bend.from[i]];
      int m = b.id.size();
      for (int q = 0; q < m; q++) {
        f[q] = {};
        for (int j = 0; j < 9; j++)
          f[q] -= w[j] * b.row[j * m + q];
      }
      // The energy also falls when the rest curvature turns towards the
      // present one: d(k.w) = turn . (w x k).
      for (int j = 0; j < 9; j++)
        torque += cross(w[j], k[j]);
      auto &t = s.sheet[b.tri];
      V3 a = x[t[1]] - x[t[0]], c = x[t[2]] - x[t[0]], nn = cross(a, c);
      double twice = norm(nn), la = norm(a);
      nn = nn * (1 / twice);
      V3 e1 = a * (1 / la), e2 = cross(nn, e1);
      // Turn of the frame for corner moves: about e1 and e2 from the normal,
      // about n from the first edge.
      double hc = twice / la, s1 = dot(c, e1) / la;
      double t1 = dot(torque, e1), t2 = dot(torque, e2), tn = dot(torque, nn);
      V3 g1 = nn * (-t2 / la - t1 * s1 / hc) + e2 * (tn / la),
         g2 = nn * (t1 / hc);
      int id[3];
      for (int q = 0; q < m; q++)
        for (int j = 0; j < 3; j++)
          if (b.id[q] == t[j])
            id[j] = q;
      f[id[1]] -= g1;
      f[id[2]] -= g2;
      f[id[0]] += g1 + g2;
    });
  }

  // Share of the negative curvature of compressed cloth that is left out.
  // Zero is the exact matrix. Raised only when that has no minimum.
  double safe = 0;
  std::vector<std::array<M3, 3>> hf; // uu, uv, vv
  std::vector<std::array<V3, 2>> gf;
  void stretch() {
    hf.resize(el.size()), gf.resize(el.size());
    average(x);
    each(el.size(), [&](int64_t t) {
      auto &m = el[t];
      V3 f[2];
      double q[3];
      strain(x, t, f, q);
      double z = m.damp / h;
      for (int a = 0; a < 2; a++) {
        double l = q[a] + whole,
               g = m.own[a] * (q[a] + z * (q[a] - before[3 * t + a]));
        for (int i : s.sheet[t])
          g += pull[i][a] / 3;
        V3 u = f[a] * (1 / l);
        gf[t][a] = u * g;
        double side = std::max(0., g / l) + (1 - safe) * std::min(0., g / l);
        hf[t][a * 2] = eye(side) + outer(u, u) * (m.own[a] * (1 + z) - side);
      }
      double g = m.shear * (q[2] + z * (q[2] - before[3 * t + 2])),
             kk = m.shear * (1 + z), b = safe * std::abs(g) / 2;
      gf[t][0] += f[1] * g, gf[t][1] += f[0] * g;
      hf[t][0] += outer(f[1], f[1]) * kk + eye(b);
      hf[t][2] += outer(f[0], f[0]) * kk + eye(b);
      hf[t][1] = outer(f[1], f[0]) * kk + eye(g > 0 ? g - b : g + b);
    });
    each(c, [&](int64_t i) {
      for (int k = ring.start[i]; k < ring.start[i + 1]; k++)
        lean[k] = {};
      for (int k = corner.start[i]; k < corner.start[i + 1]; k++) {
        int t = corner.col[k] / 4, at = corner.col[k] % 4;
        double w = el[t].area / patch[i].area;
        V3 f[2];
        double q[3];
        strain(x, t, f, q);
        for (int a = 0; a < 2; a++)
          for (int j = 0; j < 3; j++)
            lean[ringSlot[9 * t + 3 * at + j]][a] +=
                f[a] * (w * el[t].b[j][a] / (q[a] + whole));
      }
    });
    each(block.size(), [&](int64_t e) {
      M3 q;
      for (int k = entry.start[e]; k < entry.start[e + 1]; k++) {
        int t = entry.col[k] / 16, i = entry.col[k] / 4 % 4, j = entry.col[k] % 4;
        auto &m = el[t];
        q += (hf[t][0] * (m.b[i][0] * m.b[j][0]) +
              hf[t][2] * (m.b[i][1] * m.b[j][1]) +
              hf[t][1] * (m.b[i][0] * m.b[j][1]) +
              transposed(hf[t][1]) * (m.b[i][1] * m.b[j][0])) *
             m.area;
        // The volume's second derivative: the third corner turns the force.
        if (pumped() && i != j) {
          auto &f = s.sheet[t];
          V3 l = (x[f[3 - i - j]] - x[f[i]]) * ((j - i + 3) % 3 == 1 ? 1. : -1.);
          l = l * (bag[bagOf[t]].sign * bag[bagOf[t]].press * (1 - safe) / 6);
          q += M3{{0, -l.z, l.y, l.z, 0, -l.x, -l.y, l.x, 0}};
        }
      }
      block[e] = q;
    });
    if (inside.none())
      return;
    inside.look(x, x0, h, std::min(safe, 1.));
    each(c, [&](int64_t i) {
      auto from = mesh.col.begin() + mesh.start[i], to = mesh.col.begin() + mesh.start[i + 1];
      inside.row(i, [&](int j, const M3 &b) { block[std::lower_bound(from, to, j) - mesh.col.begin()] += b; });
    });
  }

  // Air. A triangle feels the dynamic pressure of what blows across it and a
  // little friction of what blows along it, 1.17 and 0.02 times rho u^2 / 2
  // (square plate and turbulent skin, Hoerner 1965). The factor |u| is the one
  // from the start of the step, so that the rest is a quadratic form that only
  // takes energy out of the difference to the wind.
  V3 gust;
  std::vector<M3> breeze;          // N/m
  std::vector<V3> blown;           // where the wind alone would carry the point
  // A push has its direction from the triangle and its strength from how squarely
  // that faces it, twice: once for the area in the way, once for the angle.
  std::vector<V3> thrust;          // N, none without a push
  void blow() {
    bool hard = std::any_of(s.loads.begin(), s.loads.end(), [](auto &k) { return norm(k.push) > 0; });
    // An open piece has no volume whose energy could stand for its pressure, so that is a push as well.
    bool uneven = !s.blown.empty() && (pumped() || weighed()) || std::any_of(bag.begin(), bag.end(), [&](auto &b) { return !b.closed && load(b).pressure != 0; });
    thrust.assign(hard || uneven ? c : 0, {});
    level();
    if (uneven) { // what they feel less, as it is at the start
      if (pumped())
        fill();
      for (size_t t = 0; t < el.size(); t++) {
        auto &b = bag[bagOf[t]];
        auto &f = s.sheet[t];
        double share = s.blown.empty() ? 1 : s.blown[t];
        V3 a = cross(x[f[1]] - x[f[0]], x[f[2]] - x[f[0]]) * (b.sign / 6);
        for (int i : f)
          thrust[i] += b.closed ? a * ((share - 1) * ((pumped() ? b.press : 0) + load(b).filling * dot(x[i] - b.top, s.gravity))) : a * (share * load(b).pressure);
      }
    }
    if (hard)
      for (size_t f = 0; f < el.size(); f++) {
        auto &t = s.sheet[f];
        V3 a = cross(x[t[1]] - x[t[0]], x[t[2]] - x[t[0]]);
        double area = norm(a) / 2;
        if (!(area > 0))
          continue;
        for (int i : t)
          thrust[i] += a * (dot(a, load(s.fabric.empty() ? 0 : s.fabric[f]).push) / (12 * area));
      }
    if (!(s.air > 0))
      return;
    breeze.assign(c, {}), blown.assign(c, {});
    for (size_t f = 0; f < el.size(); f++) {
      auto &t = s.sheet[f];
      V3 a = cross(x[t[1]] - x[t[0]], x[t[2]] - x[t[0]]);
      double area = norm(a) / 2;
      if (!(area > 0))
        continue;
      V3 z = a * (.5 / area), u = gust - (v[t[0]] + v[t[1]] + v[t[2]]) * (1 / 3.);
      double q = s.air * area / 2 / 3 / h, across = 1.17 * std::abs(dot(u, z)), along = .02 * norm(u);
      M3 k = eye(q * along) + outer(z, z) * (q * (across - along));
      for (int i : t)
        breeze[i] += k;
    }
    each(c, [&](int64_t i) { blown[i] = x0[i] + gust * h; });
  }
  // Each connected piece of cloth is a bag; skins of solids are none. A closed one may hold a fixed
  // amount of air, which presses the harder the less room it has. An open one has no inside but by
  // the way its triangles are wound.
  struct Bag {
    double sign = 1, room = 0; // which makes the volume of a closed one positive, and that at rest
    double unit = 1;           // m3, a power of two: the card counts volume in it
    bool closed = true;
    int fabric = 0;
    double press = 0, firm = 0; // now, and by how much more per volume lost; of an open one see blow()
    V3 top;                     // of what fills it, nothing presses there
  };
  std::vector<Bag> bag;
  std::vector<int> bagOf;  // of each triangle of cloth
  std::vector<int> bagAt;  // of each point, 0 for those of solids, on which no bag presses
  std::vector<V3> swell;   // volume per move of each point
  // Open pieces that seams make a closed one of: a bag of its own from when all of them are closed. What it holds at rest is
  // what was between the pieces at the start, as if the threads were its sides.
  struct Sewn {
    int bag;
    std::vector<int> seams, tris, was; // was: the bag of each of its triangles while it is open
    std::vector<Tri> sides;            // between the rims. A closed seam is still as wide as the cloth is thick
  };
  std::vector<Sewn> sewn;
  // All triangles around bags, with the sides of what is sewn.
  template <class F> void skins(F f) const {
    for (size_t t = 0; t < el.size(); t++)
      f(s.sheet[t], bagOf[t]);
    for (auto &j : sewn)
      if (bag[j.bag].closed)
        for (auto &t : j.sides)
          f(t, j.bag);
  }

  void bags() {
    std::vector<int> root(c), id(c, -1);
    std::iota(root.begin(), root.end(), 0);
    auto find = [&](int i) {
      while (root[i] != i)
        i = root[i] = root[root[i]];
      return i;
    };
    std::map<std::pair<int, int>, int> sides;
    std::vector<std::array<int, 3>> cloth(s.sheet.begin(), s.sheet.begin() + el.size());
    for (auto &t : cloth)
      for (int k = 0; k < 3; k++) {
        root[find(t[k])] = find(t[(k + 1) % 3]);
        sides[{t[k], t[(k + 1) % 3]}]++;
      }
    std::vector<double> area;
    bagAt.assign(c, 0);
    for (size_t t = 0; t < cloth.size(); t++) {
      auto &f = cloth[t];
      int &k = id[find(f[0])];
      if (k < 0)
        k = bag.size(), bag.push_back({}), bag[k].fabric = s.fabric.empty() ? 0 : s.fabric[t], area.push_back(0);
      bagOf.push_back(k);
      for (int i : f)
        bagAt[i] = k;
      area[k] += norm(cross(x[f[1]] - x[f[0]], x[f[2]] - x[f[0]])) / 2;
    }
    for (auto &[e, times] : sides)
      if (auto o = sides.find({e.second, e.first}); times != 1 || o == sides.end())
        bag[bagAt[e.first]].closed = false;
    auto v = volumes(x);
    for (size_t k = 0; k < bag.size(); k++) {
      auto &b = bag[k];
      if (b.closed)
        b.sign = v[k] < 0 ? -1 : 1, b.room = std::abs(v[k]);
      // No surface holds more than a ball of its area. The card's sums go to 2048 units, so there is room for 16 times that.
      for (double ball = area[k] * sqrt(area[k]) / (6 * sqrt(pi)); ball > 128 * b.unit;)
        b.unit *= 2;
    }
    if (seam.empty())
      return;
    Sets place(c), whole(bag.size()); // what is one point once it is sewn, and what is one piece
    std::vector<char> clad(c);
    for (auto &f : cloth)
      for (int i : f)
        clad[i] = !bag[bagAt[i]].closed;
    std::vector<int> draws; // seams between the rims of open pieces
    for (size_t i = 0; i < seam.size(); i++)
      if (auto &k = seam[i]; clad[k.a] && clad[k.b])
        place.join(k.a, k.b), whole.join(bagAt[k.a], bagAt[k.b]), draws.push_back(i);
    std::map<int, std::map<std::pair<int, int>, std::vector<std::pair<int, int>>>> rims; // of each whole: its sides without a neighbour
    for (auto &[e, times] : sides)
      if (int a = place.of(e.first), b = place.of(e.second); clad[e.first] && !sides.count({e.second, e.first}) && a != b)
        rims[whole.of(bagAt[e.first])][{a, b}].push_back(e);
    for (auto &[k, rim] : rims) {
      Bag b{.fabric = bag[k].fabric};
      Sewn j{int(bag.size())};
      double all = 0;
      bool fits = true;
      for (auto &[e, mine] : rim) {
        auto other = rim.find({e.second, e.first});
        fits = fits && other != rim.end() && other->second.size() == mine.size();
        for (size_t i = 0; i < mine.size() && fits && e.first < e.second; i++) { // the threads between two sides
          auto [p, q] = mine[i];
          auto [u, w] = other->second[i];
          for (Tri t : {Tri{p, w, u}, Tri{p, u, q}})
            if (t[0] != t[1] && t[1] != t[2] && t[2] != t[0])
              j.sides.push_back(t);
        }
      }
      if (!fits)
        continue;
      for (size_t t = 0; t < cloth.size(); t++)
        if (!bag[bagOf[t]].closed && whole.of(bagOf[t]) == k) {
          j.tris.push_back(t), j.was.push_back(bagOf[t]);
          auto &f = cloth[t];
          all += norm(cross(x[f[1]] - x[f[0]], x[f[2]] - x[f[0]])) / 2;
        }
      for (int i : draws)
        if (whole.of(bagAt[seam[i].a]) == k)
          j.seams.push_back(i);
      while (all * sqrt(all) / (6 * sqrt(pi)) > 128 * b.unit)
        b.unit *= 2;
      bag.push_back(b), sewn.push_back(j), bundle(j, true);
      double held = volumes(x).back();
      bundle(j, false);
      // Sheets that lie on each other, as far as coordinates of single precision can say, are as they are wound.
      bag.back().room = std::abs(held), bag.back().sign = held < -1e-6 * all * sqrt(all) ? -1 : 1;
    }
  }
  void bundle(const Sewn &j, bool on) {
    bag[j.bag].closed = on;
    for (size_t i = 0; i < j.tris.size(); i++) {
      bagOf[j.tris[i]] = on ? j.bag : j.was[i];
      for (int k : s.sheet[j.tris[i]])
        bagAt[k] = bagOf[j.tris[i]];
    }
  }
  // Where a frame begins: which of them are closed by now. True if that is news.
  bool fasten() {
    bool news = false;
    for (auto &j : sewn) {
      bool on = std::all_of(j.seams.begin(), j.seams.end(), [&](int i) { return seam[i].knot; });
      if (on == bag[j.bag].closed)
        continue;
      bundle(j, on), news = true;
      if (on && !(volumes(x)[j.bag] > 0)) // nothing can fill what has no inside
        bundle(j, false);
    }
    return news;
  }
  std::vector<double> volumes(const std::vector<V3> &x) const {
    std::vector<double> v(bag.size());
    V3 o = x[0];
    skins([&](const Tri &f, int k) { v[k] += bag[k].sign * dot(x[f[0]] - o, cross(x[f[1]] - o, x[f[2]] - o)) / 6; });
    return v;
  }
  // Energy of the air inside and outside. The one that fills a bag keeps its
  // temperature.
  double air(const std::vector<V3> &x) const {
    double e = 0;
    auto v = volumes(x);
    for (size_t k = 0; k < bag.size(); k++) {
      auto &b = bag[k];
      if (!b.closed)
        continue;
      if (!filled(b))
        e -= pressing(b) * v[k];
      else if (v[k] > 0)
        e += (load(b).gas - pressing(b)) * (v[k] - b.room) - load(b).gas * b.room * log(v[k] / b.room);
      else
        e = 1e300;
    }
    return e;
  }
  // What fills closed pieces, by its weight: filling times the integral of g . r over the
  // inside, r from the top. Each triangle stands for the wedge between it and the top.
  void level() {
    if (!weighed())
      return;
    std::vector<double> low(bag.size(), 1e300);
    for (size_t t = 0; t < el.size(); t++)
      for (int i : s.sheet[t])
        if (double z = dot(x[i], s.gravity); z < low[bagOf[t]])
          low[bagOf[t]] = z, bag[bagOf[t]].top = x[i];
  }
  double weigh(const std::vector<V3> &x) const {
    double e = 0;
    skins([&](const Tri &f, int k) {
      if (auto &b = bag[k]; b.closed) {
        V3 p = x[f[0]] - b.top, q = x[f[1]] - b.top, r = x[f[2]] - b.top;
        e -= b.sign * load(b).filling * dot(p, cross(q, r)) / 6 * dot(p + q + r, s.gravity) / 4;
      }
    });
    return e;
  }
  std::vector<V3> weights; // its force on each point
  void weigh() {
    weights.assign(weighed() ? c : 0, {});
    if (weighed())
      skins([&](const Tri &f, int k) {
        if (auto &b = bag[k]; b.closed) {
          V3 p[3];
          for (int k = 0; k < 3; k++)
            p[k] = x[f[k]] - b.top;
          double deep = dot(p[0] + p[1] + p[2], s.gravity), room = dot(p[0], cross(p[1], p[2]));
          for (int k = 0; k < 3; k++)
            weights[f[k]] += (cross(p[(k + 1) % 3], p[(k + 2) % 3]) * deep + s.gravity * room) * (b.sign * load(b).filling / 24);
        }
      });
  }
  void fill() {
    if (!pumped())
      return;
    auto v = volumes(x);
    for (size_t k = 0; k < bag.size(); k++) {
      auto &b = bag[k];
      b.press = b.closed ? pressing(b) : 0, b.firm = 0;
      if (filled(b)) {
        double all = load(b).gas * b.room / v[k];
        b.press = pressing(b) + all - load(b).gas, b.firm = all / v[k];
      }
    }
    swell.resize(c);
    each(c, [&](int64_t i) {
      V3 g;
      for (int k = corner.start[i]; k < corner.start[i + 1]; k++) {
        int t = corner.col[k] / 4, a = corner.col[k] % 4;
        auto &f = s.sheet[t];
        g += cross(x[f[(a + 1) % 3]] - x[f[a]], x[f[(a + 2) % 3]] - x[f[a]]);
      }
      swell[i] = g * (bag[bagAt[i]].sign / 6);
    });
    for (auto &j : sewn)
      if (auto &b = bag[j.bag]; b.closed)
        for (auto &f : j.sides)
          for (int k = 0; k < 3; k++)
            swell[f[k]] += cross(x[f[(k + 1) % 3]] - x[f[k]], x[f[(k + 2) % 3]] - x[f[k]]) * (b.sign / 6);
  }

  void patches() {
    patch.resize(c);
    std::vector<std::vector<int>> in(c), at(n);
    std::vector<std::array<double, 2>> least(c);
    for (size_t t = 0; t < el.size(); t++)
      for (int i : s.sheet[t]) {
        patch[i].area += el[t].area, patch[i].damp.add(el[t].damp, el[t].area);
        const double weight = s.fabrics[s.fabric.empty() ? 0 : s.fabric[t]].density * 9.81;
        for (int a = 0; a < 2; a++) // pi^2 B / l^2 at the bending length l
          least[i][a] += el[t].area * pi * pi * std::cbrt(el[t].bend[a] * weight * weight);
        for (int a = 0; a < 2; a++)
          patch[i].k[a] += el[t].area * el[t].k[a].k, patch[i].own[a] += el[t].area * el[t].own[a],
              patch[i].buckle[a] += el[t].area * pi * pi * el[t].bend[a];
        for (int j : s.sheet[t])
          if (std::find(in[i].begin(), in[i].end(), j) == in[i].end())
            in[i].push_back(j);
      }
    list(ring, in);
    ringOf.resize(ring.col.size());
    for (int i = 0; i < c; i++)
      for (int k = ring.start[i]; k < ring.start[i + 1]; k++)
        ringOf[k] = i, at[ring.col[k]].push_back(k);
    list(seen, at);
    for (size_t t = 0; t < el.size(); t++)
      for (int i : s.sheet[t])
        for (int j : s.sheet[t])
          ringSlot.push_back(std::find(ring.col.begin() + ring.start[i],
                                       ring.col.begin() + ring.start[i + 1], j) -
                             ring.col.begin());
    for (auto &p : patch)
      if (p.area > 0)
        for (int a = 0; a < 2; a++) // a patch is about three cells of the mesh
          p.k[a] /= p.area, p.own[a] /= p.area, p.buckle[a] = std::max(p.buckle[a] / (p.area / 3), least[&p - patch.data()][a]) / p.area;
    mean.resize(c), pull.resize(c), rise.resize(c), work.resize(c), lean.resize(ring.col.size());
    now3.resize(el.size());
  }

  // How hard the threads around a point are pulled where the cloth was drawn, as taut() counts it. That is what whoever set Shrink
  // or a rest shape wants, and nothing there slips off for it.
  std::vector<double> meant;
  void drawnOut() {
    meant.assign(c, 0);
    std::vector<std::array<double, 2>> e(c);
    for (size_t t = 0; t < el.size(); t++) {
      V3 f[2];
      double q[3];
      strain(x, t, f, q);
      for (int i : s.sheet[t])
        for (int a = 0; a < 2; a++)
          e[i][a] += el[t].area / patch[i].area * q[a];
    }
    for (int i = 0; i < c; i++)
      for (int a = 0; a < 2 && mass[i] > 0; a++) {
        double f = 0;
        for (int k = corner.start[i]; k < corner.start[i + 1] && e[i][a] > 0; k++) {
          auto &m = el[corner.col[k] / 4];
          f += m.area / patch[i].area * m.k[a](e[i][a]).force;
        }
        if (double pulled = f * point[i] / (mass[i] * o.slips); pulled > 1e-3)
          meant[i] = std::max(meant[i], pulled);
      }
  }

  // Mean strains, less what damping remembers, and the tension they cause.
  void average(const std::vector<V3> &x) {
    each(el.size(), [&](int64_t t) {
      V3 f[2];
      strain(x, t, f, now3[t].data());
    });
    each(c, [&](int64_t i) {
      double q[2]{}, z[2]{}, w = 0;
      for (int k = corner.start[i]; k < corner.start[i + 1]; k++) {
        int t = corner.col[k] / 4;
        for (int a = 0; a < 2; a++)
          q[a] += el[t].area * now3[t][a],
              z[a] += el[t].area * (now3[t][a] - before[3 * t + a]);
        w += el[t].area;
      }
      for (int a = 0; a < 2; a++) {
        mean[i][a] = w > 0 ? q[a] / w : 0;
        pull[i][a] = rise[i][a] = work[i][a] = 0;
        if (!(w > 0))
          continue;
        if (mean[i][a] < 0) {
          auto f = patch[i].squash(mean[i][a], a);
          double e = mean[i][a], own = patch[i].own[a];
          pull[i][a] = f.force - own * e, rise[i][a] = f.slope - own, work[i][a] = f.energy - own * e * e / 2;
        } else for (int k = corner.start[i]; k < corner.start[i + 1]; k++) {
          auto &m = el[corner.col[k] / 4];
          double part = m.area / w, e = mean[i][a];
          auto f = m.k[a](e);
          pull[i][a] += part * (f.force - m.own[a] * e);
          rise[i][a] += part * (f.slope - m.own[a]);
          work[i][a] += part * (f.energy - m.own[a] * e * e / 2);
        }
        if (double g = (patch[i].k[a] - patch[i].own[a]) * patch[i].damp / h; g != 0) { // k z (Q - Q0)
          double by = z[a] / w;
          pull[i][a] += g * by, rise[i][a] += g, work[i][a] += g * by * by / 2;
        }
      }
    });
  }

  void assemble() {
    double t0 = now();
    mover.clear();
    for (int i = 0; i < n; i++)
      if (!held[i])
        mover.push_back(i);
    fill(), weigh();
    stretch();
    curvedGradient();
    contacts();
    each(n, [&](int64_t i) {
      V3 g;
      if (i < c) {
        g = (x[i] - y[i]) * (held[i] ? 0 : mass[i] * inert[i]) + (x[i] - lure[i]) * strength[i] + (x[i] - goal[i]) * tied(i);
        if (double k = calmed(i))
          g += (x[i] - goal[i] - (x0[i] - was[i])) * k;
        if (s.air > 0)
          g += breeze[i] * (x[i] - blown[i]);
        if (!thrust.empty())
          g += thrust[i] * -1;
        if (!weights.empty())
          g += weights[i] * -1;
        for (int k = bend.k.start[i]; k < bend.k.start[i + 1]; k++) {
          int j = bend.k.col[k];
          g += x[j] * bend.k.val[k];
          if (viscous)
            g += (x[j] - x0[j]) * (bend.slow[k] / h);
        }
        for (int k = corner.start[i]; k < corner.start[i + 1]; k++) {
          int t = corner.col[k] / 4, a = corner.col[k] % 4;
          g += (gf[t][0] * el[t].b[a][0] + gf[t][1] * el[t].b[a][1]) * el[t].area;
        }
        if (!inside.none())
          g += inside.gradient(i);
        if (pumped())
          g -= swell[i] * bag[bagAt[i]].press;
        for (int k = bend.gather.start[i]; k < bend.gather.start[i + 1]; k++)
          g += curvedForce[bend.gather.col[k]];
      }
      else if (yield[i] > 0) {
        V3 u = x[i] - goal[i];
        double l = 1 / sqrt(dot(u, u) + start * start), f = yield[i] * (l + 1 / depth);
        g = u * f;
        firm[i - c] = eye(f * (1 + calm)) + outer(u, u) * (-yield[i] * l * l * l);
      }
      for (int k = at.start[i]; k < at.start[i + 1]; k++)
        g += push[at.col[k] / 4][at.col[k] % 4];
      grad[i] = g;
    });
    r.tAssemble += now() - t0;
  }

  void contacts() {
    spring.clear(), push.clear(), turn.clear(), pressed.clear();
    r.contacts = 0;
    for (size_t i = 0; i < pair.size(); i++) {
      auto &p = pair[i];
      auto &q = near[i];
      r.gap = std::min(r.gap, q.d);
      if (q.d >= p.reach)
        continue;
      r.contacts++;
      V3 ga, gb;
      double m = fade(p, x.data(), ga, gb), u = p.gap(q.d),
             a = p.area * p.push, z = soften(p),
             f = m * a * (barrier1(u) + z * brake1(u, p.from)),
             e = a * p.layer() * (barrier(u) + z * brake(u, p.from));
      Spring k;
      std::array<V3, 4> g;
      for (int j = 0; j < 4; j++)
        k.v[j] = p.v[j], k.w[j] = q.w[j], g[j] = q.n * (f * q.w[j]);
      if (p.edges)
        g[0] -= ga * e, g[1] += ga * e, g[2] -= gb * e, g[3] += gb * e;
      double firm = m * a / p.layer() * (barrier2(u) + z * brake2(u, p.from));
      k.k = outer(q.n, q.n) * firm;
      pressed.push_back({{k.v[0], k.v[1], k.v[2], k.v[3]}, {k.w[0], k.w[1], k.w[2], k.w[3]}, q.n, firm > 0 ? f / firm : 0, firm});
      spring.push_back(k), push.push_back(g);
      turn.push_back(sliding(p, q, x.data(), f));
    }
    double eps = o.slip * h;
    for (auto &p : rub) {
      V3 u = given(p);
      double l = norm(u), g = l >= eps ? 1 / l : (2 - l / eps) / eps;
      Spring k;
      std::array<V3, 4> f;
      for (int j = 0; j < 4; j++)
        k.v[j] = p.v[j], k.w[j] = p.w[j], f[j] = u * (p.force * g * p.w[j]);
      k.k = (eye(1) + outer(p.n, p.n) * -1) * (p.force * g);
      p.u = u;
      if (l > 0) {
        double along = l >= eps ? 0 : (2 - 2 * l / eps) / eps;
        k.k += outer(u, u) * (p.force * (along - g) / (l * l));
      }
      if (double z = p.soak(gap(p, x)); z < 0) {
        for (int j = 0; j < 4; j++)
          f[j] += p.n * (p.brake / h * z * p.w[j]);
        k.k += outer(p.n, p.n) * (p.brake / h);
      }
      spring.push_back(k), push.push_back(f);
    }
    for (auto &p : seam) {
      V3 u = x[p.a] - x[p.b];
      double l = norm(u);
      if (l <= p.length)
        continue;
      u = u * (1 / l);
      auto [_, f, stiff] = p.pull(l, hold(p));
      Spring k{{p.a, p.b, p.a, p.a}, {1, -1, 0, 0}, eye(f / l) + outer(u, u) * (stiff - f / l)};
      spring.push_back(k), push.push_back({u * f, u * -f, V3{}, V3{}});
    }
    for (auto &p : s.struts) {
      V3 u = x[p.a] - x[p.b];
      double l = norm(u), z = l - p.length, stiff = z > 0 ? p.pull : p.push, f = stiff * z;
      if (p.damping > 0)
        f += p.damping / h * (l - norm(x0[p.a] - x0[p.b])), stiff += p.damping / h;
      if (!(stiff > 0) || !(l > 0))
        continue;
      u = u * (1 / l);
      // Pushed together it would rather turn away. The matrix leaves that out.
      double across = std::max(0., f / l);
      Spring k{{p.a, p.b, p.a, p.a}, {1, -1, 0, 0}, eye(across) + outer(u, u) * (stiff - across)};
      spring.push_back(k), push.push_back({u * f, u * -f, V3{}, V3{}});
    }
    gather();
  }

  void gather() {
    at.start.assign(n + 1, 0);
    for (auto &k : spring)
      for (int j : k.v)
        at.start[j + 1]++;
    for (int i = 0; i < n; i++)
      at.start[i + 1] += at.start[i];
    at.col.resize(at.start[n]);
    std::vector<int> fill(at.start.begin(), at.start.end() - 1);
    for (size_t i = 0; i < spring.size(); i++)
      for (int j = 0; j < 4; j++)
        at.col[fill[spring[i].v[j]]++] = i * 4 + j;
  }

  // Normal force and directions for friction. Held while the step is solved,
  // then taken from the result and solved again until that changes nothing.
  bool touching() const {
    for (size_t i = 0; i < pair.size(); i++)
      if (near[i].d < pair[i].reach)
        return true;
    return false;
  }

  static std::array<int, 5> name(const Pair &p) {
    return {p.v[0], p.v[1], p.v[2], p.v[3], p.edges};
  }

  void part() {
    for (size_t i = 0; i < pair.size(); i++) {
      auto &p = pair[i];
      auto &q = near[i];
      if (!(q.d < .2 * p.reach) || !(fresh[p.v[0]] && fresh[p.v[1]] && fresh[p.v[2]] && fresh[p.v[3]]))
        continue;
      Rub k{};
      k.n = q.n, k.edges = p.edges, k.parting = true;
      if (!(q.d > 0)) { // touching exactly: along the normal, to the side it belongs
        k.n = p.edges ? cross(x[p.v[1]] - x[p.v[0]], x[p.v[3]] - x[p.v[2]])
                      : cross(x[p.v[2]] - x[p.v[1]], x[p.v[3]] - x[p.v[1]]);
        if (!(dot(k.n, k.n) > 0))
          continue;
        k.n = unit(k.n);
        if (p.body) {
          V3 a;
          for (int j = p.edges ? 2 : p.v[0] < c ? 1 : 0; j < (p.edges || p.v[0] < c ? 4 : 1); j++)
            a += goal[p.v[j]] * std::abs(q.w[j]);
          double side = p.v[0] < c ? 1 : -1;
          if (std::lround(wind(a + k.n * (side * p.reach))) != home[p.v[0] < c ? p.v[0] : p.v[1]])
            k.n = k.n * -1;
        }
      }
      for (int j = 0; j < 4; j++)
        k.v[j] = p.v[j], k.w[j] = q.w[j];
      k.before = .5 * p.reach;
      k.brake = 10 * p.area * p.push / p.reach * h;
      parting[name(p)] = k;
    }
    if (parting.empty())
      return;
    look = true;
    apart();
    measure(x);
  }

  // Parting pairs are not under the rule that nothing may cross.
  void apart() {
    if (!parting.empty())
      std::erase_if(pair, [&](const Pair &p) { return parting.count(name(p)); });
  }

  // Friction and landing forces follow from the contact forces, but those follow
  // from them in turn. So every contact goes a share of the way to its new force
  // each time: twice the share as long as it is sent on the same way, half when
  // it is sent back, as at an edge with two normals.
  struct Grip {
    Rub rub{};
    double lack = 0, share = 1;
  };
  std::map<std::array<int, 5>, Grip> grips;
  // How hard the threads around a point are pulled beyond what they were as drawn, as a share of what they could bear.
  double taut(int i) const {
    double most = 0;
    for (int a = 0; a < 2 && patch[i].area > 0; a++)
      most = std::max(most, pull[i][a] + patch[i].own[a] * mean[i][a]);
    return mass[i] > 0 ? most * point[i] / (mass[i] * o.slips) - meant[i] : 0;
  }
  // The share of all its grip across n that a point needs to stay where its own threads don't want it, at most 1.
  double clings(int i, V3 n, double all) const {
    V3 f{};
    for (int k = corner.start[i]; k < corner.start[i + 1]; k++) {
      int t = corner.col[k] / 4, at = corner.col[k] % 4;
      for (int a = 0; a < 2; a++)
        f += gf[t][a] * (el[t].area * el[t].b[at][a]);
    }
    const double pull = norm(f - n * dot(f, n));
    return pull < all ? pull / all : 1;
  }
  double ease = 1; // for all of them, less while the changes don't get smaller
  void grip(bool first = false) {
    if (first)
      grips.clear(), ease = 1;
    std::map<std::array<int, 5>, Rub> now;
    for (size_t i = 0; i < pair.size(); i++) {
      auto &p = pair[i];
      auto &q = near[i];
      if (q.d >= p.reach)
        continue;
      V3 a, b;
      Rub k{};
      int one = wears[p.v[0] < c ? p.v[0] : p.v[1]], other = p.body ? one : wears[p.v[p.edges ? 2 : 1]];
      double mu = p.body ? s.bodyFriction * s.fabrics[one].grip : rubs(one, other);
      if (p.body && !s.grip.empty()) {
        double all = mu = 0;
        for (int j = 0; j < 4; j++)
          if (int v = p.v[j]; v >= c)
            all += std::abs(q.w[j]), mu += std::abs(q.w[j]) * shell.at(v - c, [&](int k) { return V3{s.grip[k], 0, 0}; }).x;
        mu = (all > 0 ? mu / all : s.bodyFriction) * s.fabrics[one].grip;
      }
      k.force = -mu * fade(p, x.data(), a, b) * p.area * p.push *
                (barrier1(p.gap(q.d)) + soften(p) * brake1(p.gap(q.d), p.from));
      k.edges = p.edges, k.reach = p.reach, k.area = p.area;
      k.n = q.n;
      for (int j = 0; j < 4; j++)
        k.v[j] = p.v[j], k.w[j] = q.w[j];
      if (auto had = handed.find(name(p)); had != handed.end())
        k.kept = had->second * (o.slip * h);
      if (k.force > 0)
        now[name(p)] = k;
    }
    // Cloth that is pulled hard and held out against that by this very contact slips off it.
    std::vector<double> holds(gf.empty() ? 0 : c); // of each point, all contacts together
    for (auto &[_, k] : now)
      for (int j = 0; j < 4 && !holds.empty(); j++)
        if (k.v[j] < c)
          holds[k.v[j]] += std::abs(k.w[j]) * k.force;
    for (auto &[_, k] : now) {
      double firm = 1;
      for (int j = 0; j < 4 && !holds.empty(); j++)
        if (int v = k.v[j]; v < c && k.w[j] != 0)
          if (double hard = taut(v); hard > .5)
            firm = std::min(firm, 2 - 2 * hard * clings(v, k.n, holds[v]));
      k.force *= std::max(firm, 0.);
    }
    // A point above an edge touches both triangles there, and half a gap to the
    // side turns either direction by many degrees and moves the load from one to
    // the other. Their sum hardly changes. So friction acts across the sum of the
    // forces on a spot as large as the piece of cloth that the contact stands for.
    struct Spot {
      Rub *k;
      V3 at, n; // the place, the direction of the sum
      double wide;
    };
    std::vector<Spot> spots;
    double wide = 0;
    for (auto &[_, k] : now) {
      V3 at{};
      for (int j = 0; j < 4; j++)
        at = at + x[k.v[j]] * (std::abs(k.w[j]) / 2);
      spots.push_back({&k, at, k.n, std::max(4 * k.reach, 1.5 * sqrt(k.area))});
      wide = std::max(wide, spots.back().wide);
    }
    auto cell = [&](const V3 &p) {
      return std::array<int64_t, 3>{(int64_t)std::floor(p.x / wide), (int64_t)std::floor(p.y / wide),
                                 (int64_t)std::floor(p.z / wide)};
    };
    std::map<std::array<int64_t, 3>, std::vector<Spot *>> grid;
    for (auto &a : spots)
      grid[cell(a.at)].push_back(&a);
    for (auto &a : spots) {
      V3 sum{};
      auto c = cell(a.at);
      for (long i = 0; i < 27; i++)
        if (auto g = grid.find({c[0] + i % 3 - 1, c[1] + i / 3 % 3 - 1, c[2] + i / 9 - 1}); g != grid.end())
          for (Spot *b : g->second) {
            V3 off = b->at - a.at;
            double near = 1 - dot(off, off) / (a.wide * a.wide);
            if (near > 0)
              sum = sum + b->k->n * (near * near * b->k->force * dot(b->k->n, a.k->n));
          }
      if (norm(sum) > 0)
        a.n = sum * (1 / norm(sum));
    }
    for (auto &a : spots)
      a.k->force *= std::max(0., dot(a.k->n, a.n)), a.k->n = a.n;
    for (auto &[key, g] : grips)
      if (!now.count(key)) {
        Rub k = g.rub;
        k.force = 0;
        now[key] = k;
      }
    rub.clear();
    double all = 0, change = 0;
    for (auto &[key, k] : now) {
      auto [at, fresh] = grips.try_emplace(key);
      auto &g = at->second;
      if (fresh)
        g.rub = k, g.rub.force = 0;
      double lack = k.force - g.rub.force;
      all += k.force, change += std::abs(lack);
      if (lack * g.lack != 0)
        g.share = lack * g.lack > 0 ? std::min(1.5 * g.share, 1.) : g.share / 2;
      g.lack = lack;
      double part = g.share * ease;
      Rub l = g.rub;
      l.force = std::max(0., l.force + lack * part);
      if (k.force > 0) {
        l.n = l.n * (1 - part) + k.n * part;
        l.n = l.n * (1 / norm(l.n));
        for (int j = 0; j < 4; j++)
          l.w[j] = l.w[j] * (1 - part) + k.w[j] * part;
      }
      g.rub = l;
      if (l.force > 1e-12)
        rub.push_back(l);
    }
    off = all > 0 ? change / all : 0;
    if (o.log == 1)
      printf("  friction off %.3g of %.3g N\n", off, all);
    for (auto &[_, k] : parting)
      rub.push_back(k);
  }
  double off = 0; // how far the friction in use is from what the contacts now give, as a share
  double friction = 0; // least of cloth on cloth
  double rubs(int a, int b) const { // the friction of two fabrics
    double p = s.fabrics[a].friction, q = s.fabrics[b].friction;
    return s.between.size() ? s.between[a * s.fabrics.size() + b] : p == q ? p : sqrt(p * q);
  }

  std::vector<V3> inner;
  std::vector<double> puff;
  double thread(int i, int a) const { // stiffness of a patch
    return rise[i][a] * patch[i].area / 3;
  }
  std::vector<std::array<double, 2>> tug;
  // Points that move. Most of a body's don't, and stay 0 in all that follows.
  std::vector<int> mover;
  // The model of the energy holds for short moves: contacts are where they are now,
  // and a point that moves by the width of a triangle meets others. A round that
  // gained much less than the model said was too long, so points get more inertia in
  // the next, until rounds gain what they should (Levenberg 1944, Marquardt 1963).
  // Skin has none and hardly any stiffness once it gives way: a little out of balance
  // it would go centimetres. It gets more of its force over the distance so far.
  double calm = 0; // over the inertia of the time step, or that stiffness
  double heavy(int i) const { return mass[i] * inert[i] * (1 + calm); }
  void trust(double fall, double hoped) {
    double part = hoped > 0 ? std::max(0., fall / hoped) : 1;
    if (part < .25)
      calm = std::min((1 + calm) * std::min(10., .5 / std::max(part, .01)) - 1, 1e4);
    else if (part > .5)
      calm = calm < 1 ? 0 : (1 + calm) / 4 - 1;
    calm = std::max(calm, 0.);
  }

  template <class F> void moving(F f) const {
    each(mover.size(), [&](int64_t k) { f(mover[k]); });
  }
  template <class F> double total(F f) const {
    return sum(mover.size(), [&](int64_t k) { return f(mover[k]); });
  }

  void multiply(const std::vector<V3> &p, std::vector<V3> &out) {
    inner.resize(spring.size());
    tug.resize(c);
    each(spring.size(), [&](int64_t i) {
      auto &k = spring[i];
      V3 u;
      for (int j = 0; j < 4; j++)
        u += p[k.v[j]] * k.w[j];
      inner[i] = k.k * u;
    });
    double whole = std::max(0., 1 - safe);
    turned.resize(turn.size());
    each(turn.size(), [&](int64_t i) {
      for (int j = 0; j < 4; j++) {
        V3 u;
        for (int l = 0; l < 4; l++)
          u += turn[i][j][l] * p[spring[i].v[l]];
        turned[i][j] = u * whole;
      }
    });
    each(c, [&](int64_t i) {
      double u[2]{};
      for (int k = ring.start[i]; k < ring.start[i + 1]; k++)
        for (int a = 0; a < 2; a++)
          u[a] += dot(lean[k][a], p[ring.col[k]]);
      for (int a = 0; a < 2; a++)
        tug[i][a] = u[a] * thread(i, a);
    });
    bool puffed = std::any_of(s.loads.begin(), s.loads.end(), [](auto &k) { return k.gas > 0; });
    if (puffed) {
      puff.assign(bag.size(), 0);
      for (int i = 0; i < c; i++)
        puff[bagAt[i]] += dot(swell[i], p[i]);
    }
    moving([&](int i) {
      V3 q = i < c ? p[i] * (heavy(i) + strength[i] + tied(i) + calmed(i)) : firm[i - c] * p[i], b;
      if (i < c) {
      if (s.air > 0)
        q += breeze[i] * p[i];
      if (puffed)
        q += swell[i] * (puff[bagAt[i]] * bag[bagAt[i]].firm);
      for (int k = seen.start[i]; k < seen.start[i + 1]; k++) {
        int e = seen.col[k];
        q += lean[e][0] * tug[ringOf[e]][0] + lean[e][1] * tug[ringOf[e]][1];
      }
      for (int k = bend.k.start[i]; k < bend.k.start[i + 1]; k++)
        b += p[bend.k.col[k]] * slow(k);
      q += b;
      for (int k = mesh.start[i]; k < mesh.start[i + 1]; k++)
        q += block[k] * p[mesh.col[k]];
      }
      for (int k = at.start[i]; k < at.start[i + 1]; k++)
      {
        size_t a = at.col[k] / 4, j = at.col[k] % 4;
        q += inner[a] * spring[a].w[j];
        if (a < turn.size())
          q += turned[a][j];
      }
      out[i] = q;
    });
  }

  // The move that minimises the quadratic model of the energy plus one-sided
  // springs, which push where a pair would come closer than a fifth of its gap.
  // This sum is convex. Each round solves with the springs that push now and
  // then goes along the line to that solution as far as the sum falls. Zero
  // is the start, so the result lowers the model, and the energy for a short
  // enough step.
  void direction(bool again = false) {
    if (again)
      spring.resize(own), push.resize(own), gather();
    else {
      own = spring.size(), ahead.clear();
      release();
    }
    auto whole = grad, plain = grad;
    each(n, [&](int64_t i) {
      for (int k = at.start[i]; k < at.start[i + 1]; k++)
        if (size_t a = at.col[k] / 4; a < turn.size())
          plain[i] -= pressed[a].n * (pressed[a].stiff * pressed[a].gap * pressed[a].w[at.col[k] % 4]);
    });
    if (!again)
      safe /= 2;
    if (safe < .05)
      safe = 0;
    stretch();
    while (!direction(plain, again)) {
      again = false;
      safe = safe >= 1 ? 4 : std::min(1., std::max(.1, 2 * safe));
      if (safe > 1)
        throw std::runtime_error("the linear system has no minimum");
      stretch();
      spring.resize(own), push.resize(own), grad = plain;
      gather();
    }
    grad.swap(whole);
  }

  struct Stop {
    int v[4]{};
    double w[4]{};
    V3 n;
    double gap = 0, stiff = 0; // N/m beyond the gap
    int kind = 0; // which spring of these points, to know it again in the next round
  };
  std::vector<Stop> stop, ahead, pressed;

  // A contact pushes or lets go. Its tangent alone would pull as soon as the two
  // move apart, and open it only a little in each round. So it is a one-sided
  // spring that is pressed now.
  void release() {
    for (size_t i = 0; i < turn.size(); i++)
      spring[i].k = {};
  }
  size_t own = 0; // springs without those of the stops

  // The gap that the stops aim to leave, a little more than a move must.
  static double leave(const Pair &p, double d) {
    double g = d - p.core;
    return p.core + std::max(.2 * g, std::min(.1 * p.layer(), .95 * g));
  }
  // As stiff as the contact is there, or a hard push goes right through it.
  double wall(const Pair &p, double d) const {
    double u = p.gap(leave(p, d));
    return p.area * p.push / p.layer() * std::max(10., u < 1 ? barrier2(u) : 0);
  }

  // A contact starts without stiffness, so the tangent knows nothing of one that
  // is about to be made and the move would go deep into it. Until a contact
  // carries its nominal pressure it is also a one-sided spring: the line that
  // touches its force curve there. Sets where that begins, as a gap.
  void land(Pair &p) const {
    double lo = 0, hi = 1, soft = soften(p);
    for (int k = 0; k < 20; k++) {
      double u = (lo + hi) / 2;
      barrier1(u) + soft * brake1(u, p.from) < -1 ? lo = u : hi = u;
    }
    p.stiff = barrier2(hi) + soft * brake2(hi, p.from);
    p.begin = hi + 1 / p.stiff;
  }

  // Two surfaces stop at `leave`. A force that hardly changes until
  // it turns round, as friction does where a slip has gone back, stops there and
  // has the stiffness that it has on that spot. The tangent knows nothing of the
  // turn and would carry the point far past it.
  void stops() {
    // In blocks, joined in order.
    constexpr size_t grain = 512;
    std::vector<std::vector<Stop>> found((pair.size() + grain - 1) / grain);
    each(found.size(), [&](int64_t b) {
      for (size_t i = b * grain; i < std::min<size_t>(pair.size(), (b + 1) * grain); i++) {
        auto &p = pair[i];
        auto &q = near[i];
        if (!(q.d > 0))
          continue;
        Stop a{{p.v[0], p.v[1], p.v[2], p.v[3]}, {q.w[0], q.w[1], q.w[2], q.w[3]}, q.n, q.d - leave(p, q.d), wall(p, q.d)};
        if (a.stiff > 0)
          found[b].push_back(a);
        V3 e, f;
        a.gap = q.d - p.core - p.begin * p.layer(), a.kind = 1;
        a.stiff = a.gap > 0 ? fade(p, x.data(), e, f) * p.stiff * p.area * p.push / p.layer() : 0;
        if (a.stiff > 0)
          found[b].push_back(a);
      }
    }, 2);
    std::vector<size_t> to{pressed.size()};
    for (auto &f : found)
      to.push_back(to.back() + f.size());
    stop.resize(to.back());
    std::copy(pressed.begin(), pressed.end(), stop.begin());
    each(found.size(), [&](int64_t b) { std::copy(found[b].begin(), found[b].end(), stop.begin() + to[b]); }, 1);
    for (auto &p : rub)
      if (double l = norm(p.u); l > o.slip * h / 2 && p.force > 0)
        stop.push_back({{p.v[0], p.v[1], p.v[2], p.v[3]}, {p.w[0], p.w[1], p.w[2], p.w[3]}, p.u * (1 / l),
                        l, 2 * p.force / (o.slip * h)});
    for (int i = c; i < n; i++)
      if (!held[i]) {
        V3 u = x[i] - goal[i];
        if (double l = norm(u); l > start / 2)
          stop.push_back({{i, i, i, i}, {1, 0, 0, 0}, u * (1 / l), l, yield[i] * (1 / start + 1 / depth)});
      }
    stop.insert(stop.end(), ahead.begin(), ahead.end()); // last, so that all others keep their number
  }

  std::vector<std::array<int, 5>> pushing; // one-sided springs that pushed last, sorted
  double gained = 0; // by the direction so far: how much lower the sum is
  // `again`: a few springs more than in the last one, which is where this one starts.
  bool direction(const std::vector<V3> &plain, bool again) {
    // While springs still come and go a tenth is good enough.
    bool rough = !pair.empty() && !again;
    stops();
    size_t m = stop.size();
    std::vector<int> wall;
    std::vector<double> was(m), will(m); // gaps
    auto shift = [&](size_t i, const std::vector<V3> &by) {
      double g = 0;
      for (int j = 0; j < 4; j++)
        g += stop[i].w[j] * dot(stop[i].n, by[stop[i].v[j]]);
      return g;
    };
    // The springs of `wall` push.
    auto lay = [&] {
      spring.resize(own), push.resize(own), laid = wall;
      for (int i : wall) {
        auto &q = stop[i];
        Spring w;
        std::array<V3, 4> f;
        for (int j = 0; j < 4; j++)
          w.v[j] = q.v[j], w.w[j] = q.w[j], f[j] = q.n * (q.stiff * q.gap * q.w[j]);
        w.k = outer(q.n, q.n) * q.stiff;
        spring.push_back(w), push.push_back(f);
      }
      gather();
      each(n, [&](int64_t i) {
        grad[i] = plain[i];
        for (int e = at.start[i]; e < at.start[i + 1]; e++)
          if (at.col[e] / 4 >= int(own))
            grad[i] += push[at.col[e] / 4][at.col[e] % 4];
      });
    };
    // Mostly the springs that pushed last time push again.
    auto name = [&](size_t i) {
      auto &v = stop[i].v;
      return std::array<int, 5>{v[0], v[1], v[2], v[3], stop[i].kind};
    };
    auto begin = [&](bool bare) {
      wall.clear();
      for (size_t i = 0; i < m; i++)
        if (stop[i].gap < 0 || !bare && std::binary_search(pushing.begin(), pushing.end(), name(i)))
          wall.push_back(i);
      lay();
    };
    std::vector<V3> best(n), pull(n), step(n), more(n);
    // The line search needs a start at which prescribed points have moved.
    auto from = [&] {
      each(n, [&](int64_t i) { best[i] = held[i] ? goal[i] - x[i] : again ? d[i] : V3{}; });
      each(m, [&](int64_t i) { was[i] = stop[i].gap + shift(i, best); });
    };
    if (again) {
      from();
      for (size_t i = 0; i < m; i++)
        if (was[i] < 0)
          wall.push_back(i);
      lay();
    } else
      begin(false);
    if (!linear(!again, rough))
      return false;
    if (!again)
      from();
    bool bare = again;
    if (!again)
      gained = 0;
    for (int k = 0; k < 30; k++) {
      each(m, [&](int64_t i) { will[i] = stop[i].gap + shift(i, d); });
      std::vector<int> now;
      for (size_t i = 0; i < m; i++)
        if (will[i] < 0)
          now.push_back(i);
      bool same = now == wall;
      // Slope of the sum along the line from best to d.
      spring.resize(own), push.resize(own);
      gather();
      each(n, [&](int64_t i) { step[i] = d[i] - best[i]; });
      multiply(best, pull), multiply(step, more);
      double a = sum(n, [&](int64_t i) { return held[i] ? 0 : dot(step[i], plain[i] + pull[i]); });
      double b = sum(n, [&](int64_t i) { return held[i] ? 0 : dot(step[i], more[i]); });
      std::vector<int> some;
      for (size_t i = 0; i < m; i++)
        if (was[i] < 0 || will[i] < 0)
          some.push_back(i);
      auto slope = [&](double t) {
        double e = a + b * t;
        for (int i : some)
          e += stop[i].stiff * std::min(0., was[i] + (will[i] - was[i]) * t) * (will[i] - was[i]);
        return e;
      };
      double t = 1;
      if (slope(1) > 0) {
        double lo = 0, hi = 1;
        for (int q = 0; q < 40; q++)
          t = (lo + hi) / 2, slope(t) > 0 ? hi = t : lo = t;
        t = lo;
      }
      double fell = -(a + b * t / 2) * t;
      for (int i : some) {
        double u = std::min(0., was[i]), w = std::min(0., was[i] + (will[i] - was[i]) * t);
        fell += stop[i].stiff * (u * u - w * w) / 2;
      }
      if (o.log)
        printf("    contacts %d: fell %.3g of %.3g, share %.3g, %zu push%s\n", k, fell, gained + fell, t, now.size(), rough ? ", rough" : "");
      // Springs that were only expected to push can lead upwards. Without them the
      // direction leads downwards from where all begins.
      if (!(gained > 0) && !(fell > 1e-9 * std::abs(first)) && !bare) {
        bare = true;
        begin(true);
        if (!linear(false, rough))
          return false;
        continue;
      }
      gained += fell;
      each(n, [&](int64_t i) { best[i] += step[i] * t; });
      each(m, [&](int64_t i) { was[i] += (will[i] - was[i]) * t; });
      now.clear();
      for (size_t i = 0; i < m; i++)
        if (was[i] < 0)
          now.push_back(i);
      d = best;
      // Hardly anything left to gain, or all of it gained.
      if (same && t == 1 || fell <= (rough ? .1 : o.settle) * gained) {
        if (!rough)
          break;
        rough = false;
      }
      wall = now;
      lay();
      if (!linear(false, rough))
        return false;
      r.walls = std::max<int>(r.walls, wall.size());
    }
    each(m, [&](int64_t i) { was[i] = stop[i].gap + shift(i, d); });
    pushing.clear();
    for (size_t i = 0; i < m; i++)
      if (was[i] < 0)
        pushing.push_back(name(i));
    std::sort(pushing.begin(), pushing.end());
    return true;
  }

  // The blocks of a row of the matrix, one by one, all but the air in a bag.
  template <class F> void entries(int i, F add, bool stops = true) const {
    if (i < c) {
      M3 q = eye(heavy(i) + strength[i] + tied(i) + calmed(i));
      if (s.air > 0)
        q += breeze[i];
      add(i, q);
      for (int k = bend.k.start[i]; k < bend.k.start[i + 1]; k++)
        add(bend.k.col[k], eye(slow(k)));
      for (int k = mesh.start[i]; k < mesh.start[i + 1]; k++)
        add(mesh.col[k], block[k]);
      for (int k = seen.start[i]; k < seen.start[i + 1]; k++) {
        int e = seen.col[k], f = ringOf[e];
        V3 a = lean[e][0] * thread(f, 0), b = lean[e][1] * thread(f, 1);
        for (int g = ring.start[f]; g < ring.start[f + 1]; g++)
          add(ring.col[g], outer(a, lean[g][0]) + outer(b, lean[g][1]));
      }
    } else
      add(i, firm[i - c]);
    for (int k = at.start[i]; k < at.start[i + 1]; k++) {
      size_t a = at.col[k] / 4, j = at.col[k] % 4;
      if (a >= own && !stops)
        continue;
      auto &g = spring[a];
      for (int l = 0; l < 4; l++) {
        M3 q = g.k * (g.w[j] * g.w[l]);
        if (a < turn.size())
          q += turn[a][j][l] * std::max(0., 1 - safe);
        if (g.w[l] != 0 || a < turn.size())
          add(g.v[l], q);
      }
    }
  }
  Schwarz overall, spot, *patchwork = &overall; // of all points, and of a few
  std::vector<int> laid, known; // stops that push, and those in the preconditioner

  // Preconditioned conjugate gradients. Prescribed points keep their move.
  double first = 0, weight = 0;
  bool linear(bool fresh, bool rough) {
    double t0 = now();
    // The preconditioner follows every stop that comes or goes. One that it
    // doesn't know costs many iterations.
    std::vector<int> differ, stopped;
    if (!fresh)
      std::set_symmetric_difference(laid.begin(), laid.end(), known.begin(), known.end(), std::back_inserter(differ));
    for (int i : differ)
      for (int j = 0; j < 4; j++)
        if (stop[i].w[j] != 0)
          stopped.push_back(stop[i].v[j]);
    known = laid;
    auto read = [&](int i, auto add) { entries(i, add); };
    auto bare = [&](int i, auto add) { entries(i, add, false); };
    auto extra = [&](int i, auto add) {
      for (int k = at.start[i]; k < at.start[i + 1]; k++)
        if (size_t a = at.col[k] / 4; a >= own)
          for (int l = 0; l < 4; l++)
            if (auto &q = spring[a]; q.w[l] != 0)
              add(q.v[l], q.k * (q.w[at.col[k] % 4] * q.w[l]));
    };
    // A matrix with a minimum has one in every part of it.
    if (!(fresh ? patchwork->build(held, x, 32, read, bare, extra) : patchwork->amend(stopped, read, extra))) {
      if (o.log) puts("  no minimum in a patch");
      r.tLinear += now() - t0, r.tSetup += now() - t0;
      return false;
    }
    r.tSetup += now() - t0;
    r.solves++, r.again += !fresh, r.patches += patchwork->made.exchange(0);
    std::vector<V3> res(n), z(n), p(n), q(n);
    each(n, [&](int64_t i) { d[i] = held[i] ? goal[i] - x[i] : fresh ? V3{} : d[i]; });
    multiply(d, q);
    moving([&](int i) { res[i] = -grad[i] - q[i]; });
    patchwork->apply(res, z), p = z;
    double rz = total([&](int i) { return dot(res[i], z[i]); });
    if (!std::isfinite(rz))
      throw std::runtime_error("the linear system is not finite");
    // Each iteration lowers the energy by a * rz / 2, and what is still to come
    // is the energy of the error. The last fifth of the iterations tells how
    // much that is (Hestenes and Stiefel 1952). The residual would not: it
    // hardly shows slow movements of the whole cloth.
    std::vector<double> gain{0};
    double enough = .01 * o.speed * o.speed * weight, off = rough ? .1 : o.linear;
    int few = rough ? 5 : 10;
    int k = 0;
    for (; k < 20000 && rz > 0; k++) {
      double all = std::max(gain[k], gained);
      if (k > few && gain[k] - gain[k - std::max(few, k / 5)] <= std::max(all * off * off, enough))
        break;
      multiply(p, q);
      double pq = total([&](int i) { return dot(p[i], q[i]); });
      // At least a tenth of the inertia, or a sheet about to buckle would be
      // thrown far by a nearly singular matrix.
      double inertia = total([&](int i) { return i < c ? heavy(i) * dot(p[i], p[i]) : 0; });
      if (!(pq > .1 * inertia)) {
        if (o.log) printf("  pq %.3g inertia %.3g k %d\n", pq, inertia, k);
        r.linear += k, r.tLinear += now() - t0;
        return false;
      }
      double a = rz / pq;
      gain.push_back(gain[k] + a * rz);
      moving([&](int i) {
        d[i] += p[i] * a;
        res[i] -= q[i] * a;
      });
      patchwork->apply(res, z);
      double next = total([&](int i) { return dot(res[i], z[i]); });
      double b = next / rz;
      rz = next;
      moving([&](int i) { p[i] = z[i] + p[i] * b; });
    }
    if (fresh)
      first = gain[k];
    r.linear += k;
    r.tLinear += now() - t0;
    return true;
  }

  // The pairs known are complete while every point stays in its room. If the
  // move leaves it, look again along that move.
  void cover() {
    if (!largest(n, [&](int64_t i) {
          V3 e = x[i] + d[i];
          bool out = false;
          for (int k = 0; k < 3; k++)
            out |= e[k] > room[i].hi[k] || e[k] < room[i].lo[k];
          return double(out);
        }))
      return;
    std::vector<V3> to(n);
    each(n, [&](int64_t i) { to[i] = x[i] + d[i]; });
    search(x, to);
    measure(x);
  }

  // The share of d that each point may move safely.
  std::vector<double> allowed;
  void limit() {
    allowed.assign(n, 1);
    shorten(pair, near, x, d, held, allowed);
  }

  // The stops know how a pair is placed now. Two edges side by side, or a corner
  // that slides on to the next triangle, meet at another place than the closest
  // of this moment. The moves would then be cut short round after round. Where
  // pairs meet on the way becomes a stop as well.
  bool foresee() {
    if (!(largest(n, [&](int64_t i) { return held[i] ? 0. : 1 - allowed[i]; }) > .5))
      return false;
    std::vector<Stop> met(pair.size());
    std::vector<char> yes(pair.size());
    std::vector<double> all(n, 1);
    each(pair.size(), [&](int64_t i) {
      auto &p = pair[i];
      auto &q = near[i];
      double a = 1, far = 0;
      for (int j = 0; j < 4; j++)
        a = std::min(a, allowed[p.v[j]]), far += norm(d[p.v[j]]);
      if (a == 1 || !(q.d > 0) || far < q.d - leave(p, q.d))
        return;
      double when = 1;
      if (cloth::apart(p, x, d, all, spare(p, q.d), &when) || when == 0)
        return;
      V3 b[4];
      for (int j = 0; j < 4; j++)
        b[j] = x[p.v[j]] + d[p.v[j]] * when;
      Pair here = p;
      for (int j = 0; j < 4; j++)
        here.v[j] = j;
      Near c = nearest(here, b);
      if (!(c.d > 0))
        return;
      Stop s{{p.v[0], p.v[1], p.v[2], p.v[3]}, {c.w[0], c.w[1], c.w[2], c.w[3]}, c.n, -leave(p, q.d),
             wall(p, q.d)};
      for (int j = 0; j < 4; j++)
        s.gap += c.w[j] * dot(c.n, x[p.v[j]]);
      if (s.gap > 0)
        met[i] = s, yes[i] = 1;
    });
    size_t before = ahead.size();
    for (size_t i = 0; i < pair.size(); i++)
      if (yes[i])
        ahead.push_back(met[i]);
    if (o.log && r.newton >= o.log)
      printf("    %zu more stops\n", ahead.size() - before);
    return ahead.size() > before;
  }

#ifdef CARD
#include "card/device.inc"
#endif
  // Bodies that make room must not go through themselves: both sides of a board would pass each other, and it would come out inside out. So
  // each point goes less than half of the way to what is behind it, and each triangle keeps a fifth of its area, on the side it faces, all the
  // way: a ball that goes through its middle faces outwards again behind it. Shortens `back`, no steeper than what recedes may be.
  void stayWhole(const std::vector<V3> &full, const std::vector<std::array<int, 2>> &line, std::vector<V3> &back) {
    auto &tri = shell.drawn;
    std::vector<double> far(drawn), can(drawn, 1e300);
    std::vector<Box> box(tri.size());
    each(tri.size(), [&](int64_t t) {
      for (int k : tri[t])
        box[t].add(full[k]);
    });
    bodyTree.refit(box);
    each(drawn, [&](int64_t i) {
      if (!((far[i] = norm(back[i])) > 0))
        return;
      V3 to = back[i] * (1 / .45);
      Box b;
      b.add(full[i]), b.add(full[i] + to);
      bodyTree.walk(b, [&](int f) {
        auto &t = tri[f];
        if (ofBody[t[0]] != ofBody[i] || std::any_of(t.begin(), t.end(), [&](int k) { return norm(full[k] - full[i]) == 0; }))
          return;
        V3 e = full[t[1]] - full[t[0]], g = full[t[2]] - full[t[0]], m = cross(to, g), o = full[i] - full[t[0]];
        double det = dot(e, m);
        if (std::abs(det) < 1e-9 * norm(to) * norm(cross(e, g)))
          return;
        double x = dot(o, m) / det, y = dot(to, cross(o, e)) / det, z = dot(g, cross(o, e)) / det;
        if (x >= 0 && y >= 0 && x + y <= 1 && z >= 0 && z <= 1)
          can[i] = std::min(can[i], z * far[i]);
      });
    });
    auto shorter = [&] { // and those beside them, as far as that shortens anything
      std::vector<double> now(drawn);
      for (int k = 0; k < drawn; k++)
        now[k] = std::min(norm(back[k]), can[k]);
      for (bool less = true; less;) {
        less = false;
        for (auto [a, b] : line) {
          double l = .5 * norm(full[a] - full[b]);
          for (auto [p, q] : {std::pair{a, b}, {b, a}})
            if (now[p] > can[q] + l + 1e-9)
              now[p] = can[p] = can[q] + l, less = true;
        }
      }
      for (int k = 0; k < drawn; k++)
        if (double l = norm(back[k]); l > can[k])
          back[k] = back[k] * (can[k] / l);
    };
    shorter();
    std::vector<double> part(tri.size());
    for (int round = 0;; round++) {
      each(tri.size(), [&](int64_t f) {
        auto &t = tri[f];
        V3 e = full[t[1]] - full[t[0]], g = full[t[2]] - full[t[0]], u = back[t[1]] - back[t[0]], v = back[t[2]] - back[t[0]], z = cross(e, g);
        // along the way the area to that side is A + B s + C s^2. The first s at which it is a fifth of A
        double A = dot(z, z), B = dot(z, cross(u, g) + cross(e, v)), C = dot(z, cross(u, v)), a = .8 * A;
        part[f] = 1;
        if (!(A > 0) || dot(u, u) + dot(v, v) == 0)
          return;
        double q = B * B - 4 * C * a;
        if (double s = q < 0 ? 2 : B < 0 ? 2 * a / (-B + std::sqrt(q)) : C < 0 ? (-B - std::sqrt(q)) / (2 * C) : 2; s < 1)
          part[f] = s;
      });
      bool all = true;
      for (size_t f = 0; f < tri.size(); f++)
        if (part[f] < 1) {
          all = false;
          for (int k : tri[f])
            can[k] = std::min(can[k], round < 30 ? .95 * part[f] * norm(back[k]) : 0);
        }
      if (all)
        return;
      shorter();
    }
  }

  // What starts in a body: that recedes along its normals until nothing cuts it any more. By drawn point, how far and which way. A thin body
  // may go through itself for that, but not far: it would come out as large as the scene and sweep through all of it on its way back. Then it
  // stays whole instead, and what is still cut has to come out by itself.
  std::vector<V3> recede() {
    auto back = recede(false);
    return ranAway(back) ? recede(true) : back;
  }
  // A body gets more than three times its surface. What comes free on a short way stays below 2.1, a board that comes out inside out had 48.
  bool ranAway(const std::vector<V3> &back) const {
    std::map<int, std::array<double, 2>> area; // by body, before and after
    for (auto &t : shell.drawn) {
      V3 e = shape[t[1]] - shape[t[0]], g = shape[t[2]] - shape[t[0]], u = back[t[1]] - back[t[0]], v = back[t[2]] - back[t[0]];
      auto &a = area[ofBody[t[0]]];
      a[0] += norm(cross(e, g)), a[1] += norm(cross(e + u, g + v));
    }
    return std::any_of(area.begin(), area.end(), [](auto &a) { return a.second[1] > 3 * a.second[0]; });
  }
  std::vector<V3> recede(bool whole) {
    std::vector<V3> normal(drawn), full = shape, back(drawn);
    std::vector<double> far(drawn), side(drawn);
    for (auto &t : shell.drawn) {
      V3 z = cross(full[t[1]] - full[t[0]], full[t[2]] - full[t[0]]);
      for (int k : t)
        normal[k] += z;
    }
    for (V3 &z : normal)
      z = norm(z) > 0 ? unit(z) : z;
    std::vector<std::array<int, 2>> line;
    double most = 0;
    for (auto &t : shell.drawn)
      for (int j = 0; j < 3; j++)
        line.push_back({t[j], t[(j + 1) % 3]}), most = std::max(most, norm(full[t[j]] - full[0]));
    size_t least = SIZE_MAX;
    std::vector<V3> best;
    std::vector<std::vector<int>> hit;
    std::vector<V3> exit;
    auto place = [&] {
      for (int i = 0; i < n - c; i++)
        x[c + i] = goal[c + i] = shell.at(i, [&](int k) { return full[k] + back[k]; });
      hit = crossings(), exit.assign(c, {});
      strayed(hit, exit);
    };
    auto wrong = [&] { // points on the wrong side count as cuts do: around all of the cloth nothing is cut either
      size_t all = std::count(astray.begin(), astray.end(), 1);
      for (auto &some : hit)
        all += std::count_if(some.begin(), some.end(), [&](int g) { return g >= clothFaces; });
      return all;
    };
    for (int round = 0; round < 24; round++) {
      place();
      std::vector<double> want(drawn);
      size_t cuts = 0;
      auto raise = [&](int g, double by, double way) {
        for (int k : shell.drawn[shell.from[g - clothFaces]])
          want[k] = std::max(want[k], std::max(by, 2 * far[k])), side[k] += way;
      };
      for (int f = 0; f < clothFaces; f++)
        for (int g : hit[f])
          if (g >= clothFaces) {
            // Away from the side where the cloth belongs.
            auto &t = face[g];
            V3 z = unit(cross(x[t[1]] - x[t[0]], x[t[2]] - x[t[0]])), mid = (x[t[0]] + x[t[1]] + x[t[2]]) * (1 / 3.);
            double way = 0, deep = skin;
            for (int i : face[f])
              if (lost[i])
                way += dot(z, x[i] - mid), deep = std::max(deep, norm(exit[i] - x[i]));
            if (way == 0 && !flat(g - clothFaces)) {
              double e = 1e-3 * norm(x[t[1]] - x[t[0]]);
              way = (std::lround(wind(mid + z * e)) != home[face[f][0]]) - (std::lround(wind(mid - z * e)) != home[face[f][0]]);
            }
            cuts++, raise(g, deep, way > 0 ? 1 : way < 0 ? -1 : 0);
          }
      if (size_t now = whole ? wrong() : cuts; now < least)
        least = now, best = back;
      if (o.log)
        printf("  cuts %zu with bodies, receded by up to %.3g m\n", cuts, far.empty() ? 0 : *std::max_element(far.begin(), far.end()));
      if (!cuts)
        break;
      for (int k = 0; k < drawn; k++)
        far[k] = std::min(std::max(far[k], want[k]), most);
      // No steeper than one in two, so that it stays a surface.
      for (bool more = true; more;) {
        more = false;
        for (auto [a, b] : line) {
          double l = .5 * norm(full[a] - full[b]);
          for (auto [p, q] : {std::pair{a, b}, {b, a}})
            if (far[p] < far[q] - l - 1e-9) {
              if (side[p] == 0)
                side[p] = side[q];
              far[p] = far[q] - l, more = true;
            }
        }
      }
      auto had = back;
      for (int k = 0; k < drawn; k++)
        back[k] = normal[k] * (side[k] > 0 ? far[k] : side[k] < 0 ? -far[k] : 0);
      if (whole) {
        stayWhole(full, line, back);
        if (std::equal(back.begin(), back.end(), had.begin(), [](V3 a, V3 b) { return norm(a - b) == 0; }))
          break; // nobody can go any further
      }
    }
    back = best;
    for (int k = 0; k < drawn; k++) // and room for the contact
      if (double l = norm(best[k]); l > 0)
        best[k] = best[k] * ((l + 2 * skin) / l);
    if (!whole)
      return best;
    stayWhole(full, line, best);
    best.swap(back), place();
    if (wrong() > least) // that can be shorter than what had come free
      back = best, place();
    return back;
  }

  // What starts in something comes out of it before time starts, and where a body appears before time goes on. Nothing weighs then and no wind blows, so what is lifted out has
  // only its own stiffness against it, and stays out. Bodies recede first and then grow back, and contact takes along what lies on them.
  void sortOut(double dt) {
    if (newly = std::exchange(begins, false); !newly)
      return;
    unstick(), settleHome(), look = true;
    auto whole = [&] {
      if (swallowed())
        throw std::runtime_error("something starts wholly inside a soft body: move the two apart where that begins");
    };
    whole();
    if (early = caught(); !early)
      return;
    newly = false; // not yet: bodies grow back against what lies on them
    const double now = clock;
    fall = s.gravity;
    std::vector<V3> still(c + drawn), field0, speed = v, full = shape, back = drawn ? recede() : full;
    double far = 0;
    for (V3 a : back)
      far = std::max(far, norm(a));
    const int growing = far > 0 ? std::clamp(int(std::ceil(far / (16 * skin))), 8, 64) : 0;
    auto lie = [&](double part) {
      for (int i = 0; i < c + drawn; i++)
        still[i] = i >= c ? full[i - c] + back[i - c] * part : held[i] ? x[i] : goal[i];
    };
    lie(1);
    std::vector<V3> body(still.begin() + c, still.end());
    settle(body), shape = body;
    std::copy(goal.begin() + c, goal.end(), x.begin() + c);
    V3 weight = s.gravity, blows = gust;
    auto loads = s.loads;
    for (auto &k : s.loads) // air that is shut in stays, it holds the room
      k.push = {}, k.pressure = k.more = k.filling = 0;
    s.gravity = gust = {}, field0.swap(field), tangled = false, look = true, caught();
    // On until nothing is cut and what was squeezed on the way has come to rest, or it would jump when time starts.
    // What the scene holds in something never comes free: no more once that gets no better.
    double going = 1e300;
    size_t least = SIZE_MAX;
    for (int k = 1, last = 0; k <= growing || k < growing + 64 && (going > skin / 10 || tangled && k < last + 12); k++) {
      auto from = x;
      v.assign(n, {}), lie(std::max(0., 1 - double(k) / std::max(1, growing)));
      double part = dt / 8;
#ifdef CARD
      if (o.card && !beyond()) {
        clock = now - part; // seams wait
        onCard(part, still);
      } else
#endif
      {
        part = k > growing && !tangled ? dt : part; // one long step here: what has no speed gets nowhere in a short one
        clock = now - part;
        step(part, still, 1); // 1: what is pinned doesn't give way to a body that only grows back
      }
      if (r.cuts < least)
        least = r.cuts, last = k;
      going = largest(c, [&](int64_t i) { return norm(x[i] - from[i]); });
    }
    s.gravity = weight, gust = blows, s.loads = loads, field.swap(field0), past = {}, clock = now;
    v.resize(n); // the body's surface may have been cut finer meanwhile
    std::copy_n(speed.begin(), c, v.begin());
    for (int i = c; i < n; i++)
      v[i] = shell.at(i - c, [&](int k) { return speed[c + k]; });
    exits.clear(), late.clear(), newly = true;
    whole();
    // What nothing holds would fall on for ever from there. What is pinned stays where the scene has it.
    if (!caught() || s.body.empty())
      return;
    std::vector<V3> exit(c);
    strayed(crossings(), exit);
    Sets piece(c);
    for (int f = 0; f < clothFaces; f++)
      piece.join(face[f][0], face[f][1]), piece.join(face[f][0], face[f][2]);
    std::vector<char> hangs(c);
    for (int i = 0; i < c; i++)
      hangs[piece.of(i)] |= held[i] || tie[i] > 0 || yield[i] > 0;
    for (int i = 0; i < c; i++)
      if (astray[i] && !hangs[piece.of(i)])
        throw std::runtime_error("it is partly inside a collision object that begins there and can't come out: move the two apart where that begins");
  }

  // Held cloth is where the scene says, and held things are not kept apart from each other: both are where they have to be.
  // Bodies that bend deeply go through themselves, and a waistband pinned to such skin is carried through itself and through
  // the body. Then the free cloth beside them has nowhere to be. So where the scene moves held cloth through held cloth or
  // through a body in this frame, the points that meet are named here. Only the scene's own motion decides.
  void carried(const std::vector<V3> &target, std::vector<char> &meets) const {
    constexpr int parts = 8;
    auto fixed = [&](const auto &t) { return std::all_of(t.begin(), t.end(), [&](int k) { return s.pinned[k]; }); };
    auto at = [&](int k, double q) {
      V3 a = k < c ? goal[k] : shape[k - c];
      return a + (target[k] - a) * q;
    };
    auto swept = [&](const auto &t) {
      Box b;
      for (int k : t)
        b.add(at(k, 0)), b.add(at(k, 1));
      return b;
    };
    std::vector<std::array<int, 1>> point;
    std::vector<std::array<int, 2>> side;
    std::vector<std::array<int, 3>> tri;
    std::vector<char> pointBits, sideBits, triBits; // what goes through those of the cloth, which come first in each list
    Box all;
    for (int i = 0; i < c; i++)
      if (s.pinned[i])
        point.push_back({i}), pointBits.push_back(bits(lets.point, i)), all.add(swept(point.back()));
    if (point.empty())
      return;
    for (int e = 0; e < clothEdges; e++)
      if (std::array<int, 2> q{edge[e][0], edge[e][1]}; fixed(q))
        side.push_back(q), sideBits.push_back(bits(lets.edge, e));
    for (int f = 0; f < clothFaces; f++)
      if (std::array<int, 3> q{face[f][0], face[f][1], face[f][2]}; fixed(q))
        tri.push_back(q), triBits.push_back(bits(lets.face, f));
    for (auto &t : s.body)
      if (std::array<int, 3> q{t[0], t[1], t[2]}; swept(q).meets(all)) {
        tri.push_back(q);
        for (int k = 0; k < 3; k++) {
          point.push_back({q[k]});
          side.push_back({std::min(q[k], q[(k + 1) % 3]), std::max(q[k], q[(k + 1) % 3])});
        }
      }
    std::ranges::sort(side), side.erase(std::ranges::unique(side).begin(), side.end()); // most have two triangles, a rim one
    // Whether a point goes through a triangle on the way, or two sides through each other. They have to touch there, sides that
    // turn past being parallel don't, and to go somewhere: layers that lie on each other only tremble with the last digits.
    auto meet = [&](std::array<int, 4> v, bool sides) {
      V3 p[4], n;
      auto space = [&](double q) {
        for (int k = 0; k < 4; k++)
          p[k] = at(v[k], q);
        n = sides ? cross(p[1] - p[0], p[3] - p[2]) : cross(p[2] - p[1], p[3] - p[1]);
        return dot(n, sides ? p[2] - p[0] : p[0] - p[1]);
      };
      auto touch = [&] {
        double nn = dot(n, n);
        if (!(nn > 0))
          return false;
        if (sides) {
          V3 a = p[1] - p[0], b = p[3] - p[2], o = p[2] - p[0];
          double u = dot(cross(o, b), n) / nn, w = dot(cross(o, a), n) / nn;
          return u >= 0 && u <= 1 && w >= 0 && w <= 1 && norm(o + b * w - a * u) < skin / 10;
        }
        for (int e = 0; e < 3; e++)
          if (dot(cross(p[1 + (e + 1) % 3] - p[1 + e], p[0] - p[1 + e]), n) < 0)
            return false;
        return std::abs(dot(n, p[0] - p[1])) < skin / 10 * sqrt(nn);
      };
      double last = space(0), far = std::abs(last) / (norm(n) + 1e-30);
      bool met = false;
      for (int k = 1; k <= parts; k++) {
        double lo = double(k - 1) / parts, hi = double(k) / parts, now = space(hi), l = last;
        far = std::max(far, std::abs(now) / (norm(n) + 1e-30)), last = now;
        if (met || l < 0 == now < 0)
          continue;
        for (int half = 0; half < 24; half++) {
          double mid = (lo + hi) / 2;
          (space(mid) < 0 == l < 0 ? lo : hi) = mid;
        }
        met = touch();
      }
      return met && far > skin / 50;
    };
    auto through = [&](const auto &some, const auto &others, const auto &ofSome, const auto &ofOthers, bool sides) { // pairs of which one is cloth
      if (some.empty() || others.empty())
        return;
      std::vector<V3> mid(others.size());
      std::vector<Box> box(others.size());
      for (size_t i = 0; i < others.size(); i++)
        box[i] = swept(others[i]), mid[i] = (box[i].lo + box[i].hi) * .5;
      Tree tree;
      tree.build(mid), tree.refit(box);
      std::vector<std::vector<int>> found(some.size());
      each(some.size(), [&](int64_t i) {
        auto &a = some[i];
        tree.walk(swept(a), [&](int j) {
          auto &b = others[j];
          const bool skin = a[0] >= c, body = b[0] >= c;
          std::array<int, 4> v;
          std::copy(b.begin(), b.end(), std::copy(a.begin(), a.end(), v.begin()));
          if (skin && body || std::ranges::any_of(a, [&](int k) { return std::ranges::count(b, k) > 0; }) ||
              passing(bits(ofSome, i) | bits(ofOthers, j), a[0], b[0]) || !meet(v, sides))
            return;
          for (int k : v)
            if (k < c)
              found[i].push_back(k);
        });
      });
      for (auto &f : found)
        for (int k : f)
          meets[k] = 1;
    };
    through(point, tri, pointBits, triBits, false), through(side, side, sideBits, sideBits, true);
  }
  // Held cloth gives way as skin does (flesh): where the scene carries it through something, and where something was in its way in
  // the frame before. The whole band does: what crosses itself also stretches it to several times its length, and part of a band
  // alone has to follow that. It is held again once all of it is back.
  void pins(const std::vector<V3> &target) {
    if (s.pinned.empty())
      return;
    std::vector<char> give(c);
    carried(target, give);
    for (int i = 0; i < c; i++)
      if (s.pinned[i])
        give[i] |= norm(x[i] - goal[i]) > (yield[i] > 0 ? 4 * start : skin / 2);
    if (std::ranges::count(give, 1)) {
      std::vector<int> next;
      std::vector<std::vector<int>> beside(c);
      for (int e = 0; e < clothEdges; e++)
        if (auto [a, b] = edge[e]; s.pinned[a] && s.pinned[b])
          beside[a].push_back(b), beside[b].push_back(a);
      for (int i = 0; i < c; i++)
        if (give[i])
          next.push_back(i);
      for (size_t k = 0; k < next.size(); k++)
        for (int j : beside[next[k]])
          if (!give[j])
            give[j] = 1, next.push_back(j);
    }
    for (int i = 0; i < c; i++)
      if (s.pinned[i])
        held[i] = !give[i], yield[i] = give[i] ? GRIP * covers(i) : 0;
  }

  // A step that is not solved is taken again in two halves.
  Report step(double dt, const std::vector<V3> &target, int depth = 0) {
    if (!depth)
      pins(target);
#ifdef CARD
    if (o.card) {
      if (auto what = beyond())
        throw std::runtime_error(std::string("the card can't do this yet: ") + what);
      try {
        return caught() || rising() ? out(dt, target) : onCard(dt, target);
      } catch (std::bad_alloc &) {
        throw;
      } catch (std::exception &e) {
        throw std::runtime_error(std::string("the card failed: ") + e.what());
      }
    }
#endif
    auto had = alone;
    refine({target.begin() + c, target.end()}, dt);
    auto from = x, speed = v, path = goal, last = shape;
    auto stiff = held;
    auto give = yield;
    auto before = past;
    auto stood = handed;
    double began = clock;
    Report a = attempt(dt, target);
    a.parts = 1;
    if (a.solved && a.arrived || depth >= o.halvings)
      return a;
    if (o.log)
      printf("  halved to %.3g s: arrived %d correction %.3g\n", dt / 2, a.arrived,
             a.correction);
    x = from, v = speed, past = before, handed = stood, alone = had, goal = path, held = stiff, yield = give, clock = began, shape = last;
    auto mid = target;
    for (int i = 0; i < c + drawn; i++)
      if (i >= c || held[i] || tie[i] > 0 || yield[i] > 0)
        mid[i] = ((i >= c ? last[i - c] : held[i] ? from[i] : path[i]) + target[i]) * .5;
    Report b = step(dt / 2, mid, depth + 1);
    if (!b.arrived)
      return b;
    Report q = step(dt / 2, target, depth + 1);
    q.parts += b.parts;
    q.solved &= b.solved;
    q.friction = std::max(q.friction, b.friction);
    q.gap = std::min(q.gap, b.gap);
    q.correction = std::max(q.correction, b.correction);
    for (auto k : {&a, &b}) {
      q.newton += k->newton, q.linear += k->linear, q.searches += k->searches;
      q.tSearch += k->tSearch, q.tNear += k->tNear;
      q.tAssemble += k->tAssemble, q.tLinear += k->tLinear;
    }
    return q;
  }

  Report attempt(double dt, const std::vector<V3> &target) {
    h = dt;
    r = {};
    r.gap = 1e9;
    overall.forget();
    calm = 0;
    friction = smoothest();
    x0 = x;
    was = goal;
    for (int i = 0; i < c; i++)
      if (held[i] || tie[i] > 0 || yield[i] > 0)
        goal[i] = target[i];
    origin = x0;
    for (double &f : firmer)
      f = std::max(1., f / 2);
    if (!s.body.empty()) {
      std::vector<V3> to(target.begin() + c, target.end());
      settle(to);
      // A point that slid along the surface has other skin under it now.
      each(n - c, [&](int64_t i) {
        V3 drift = shell.at(i, [&](int k) { return to[k] - shape[k]; });
        origin[c + i] += goal[c + i] - was[c + i] - drift;
      });
      shape = to;
      soften();
    }
    y.resize(n);
    // Second order in time. BDF2 carries on a share `b` of the last step,
    //   x1 - x0 - b (x0 - x[-1]) = (h - b h[-1]) v1,   the same for v,
    // which keeps swinging and flutter that a first-order step damps away. Any
    // smaller share is consistent too. After a sudden stop the full share would
    // throw a point back at half its speed, so each point takes it only as far
    // as its acceleration goes on as before (a limiter as in shock capturing),
    // and not at all when something touches it.
    double w = past.h > 0 ? std::min(2., h / past.h) : 0, full = w * w / (1 + 2 * w);
    base.resize(n), inert.resize(n), span.resize(n);
    each(n, [&](int64_t i) {
      double b = 0;
      if (o.order > 1 && i < c && past.h > 0 && past.a.size() && !past.touched[i]) {
        V3 a = (v[i] - past.v[i]) * (1 / past.h);
        double l = dot(a, a);
        b = full * (l > 0 ? std::clamp(dot(a, past.a[i]) / l, 0., 1.) : 1);
      }
      double g = span[i] = h - b * past.h, air = 1 + (i < c ? drag[i] : 0.) * g;
      inert[i] = air / (g * g);
      base[i] = b > 0 ? x[i] + (x[i] - past.x[i]) * b : x[i];
      V3 u = b > 0 ? v[i] + (v[i] - past.v[i]) * b : v[i];
      y[i] = held[i] ? goal[i] : base[i] + (u + (field.empty() || i >= c ? s.gravity : s.gravity + field[i]) * g) * (g / air);
    });
    before.resize(3 * el.size());
    each(el.size(), [&](int64_t t) {
      V3 f[2];
      strain(x, t, f, &before[3 * t]);
    });
    fasten();
    blow();
    sew(clock += h);
    tangles();
    for (int i = 0; i < c && !shift.empty(); i++)
      y[i] += shifted(i);
    // Start as if every point went on as before, so that what rests stays put.
    weight = sum(c, [&](int64_t i) { return held[i] ? 0 : mass[i]; });
    each(n, [&](int64_t i) { d[i] = held[i] ? goal[i] - x[i] : i < c ? v[i] * h + shifted(i) : goal[i] - was[i]; });
    std::vector<V3> to(n);
    each(n, [&](int64_t i) { to[i] = x[i] + d[i]; });
    search(x, to);
    measure(x);
    safe = 0;
    part();
    grip(true);
    limit();
    move(allowed);
    int since = 0;
    bool enough = false; // friction is as near as anyone knows it
    double change = 0, last = 1e300;
    for (r.newton = 1; since < o.rounds; r.newton++) {
      if (o.look)
        o.look();
      r.arrived = largest(n, [&](int64_t i) {
                    return held[i] ? norm(goal[i] - x[i]) : 0;
                  }) == 0;
      assemble();
      if (r.arrived && since > 0 && spots())
        assemble();
      direction();
      // How far from solved: the largest move left, and the energy left as the
      // speed it could give the whole cloth.
      r.correction = std::max(
          largest(n, [&](int64_t i) { return norm(d[i]); }) / h,
          r.arrived ? sqrt(std::abs(sum(n, [&](int64_t i) {
                        return held[i] ? 0 : dot(grad[i], d[i]);
                      })) / weight)
                    : 0);
      cover();
      limit();
      for (int k = 0; k < 4 && foresee(); k++)
        direction(true), cover(), limit();
      if (o.log && r.newton >= o.log)
        trace();
      // Friction forces that are still far off aren't worth an exact answer: a
      // tenth of what their last change did is enough before the next.
      if (r.arrived && calm > 0 && r.correction <= o.speed) {
        calm = 0; // small only because it is held?
        continue;
      }
      if (r.arrived && calm == 0 && r.correction <= (since && !enough ? std::max(o.speed, std::min(.1 * change, .1 * thin / h)) : o.speed)) {
        move(allowed);
        measure(x);
        // The first round after new friction forces shows what they change.
        // They came only a part of the way, so all of it would be more.
        r.solved = rub.empty() && !touching() ? r.correction <= o.speed
                 : enough || r.passes && since == 0 && r.correction <= o.speed * ease;
        if (r.solved) {
          if (!harden())
            break;
          r.solved = false, since = 0;
          continue;
        }
        if (since == 0) // solved but for the share
          change = r.correction;
        if (r.passes) {
          double lack = change / ease;
          ease = lack < last ? std::min(2 * ease, 1.) : std::max(ease / 2, .1);
          last = lack;
        }
        grip(), harden();
        r.passes++, since = 0, r.friction = off;
        enough = off <= o.grip || r.passes >= o.passes;
        continue;
      }
      if (since++ == 0)
        change = r.correction;
      if (!r.arrived)
        move(allowed);
      else
        descend();
      if (r.newton >= 3)
        jammed();
    }
    if (past.h > 0) {
      past.a.resize(n);
      each(n, [&](int64_t i) { past.a[i] = (v[i] - past.v[i]) * (1 / past.h); });
    }
    stick();
    past.h = h, past.x = x0, past.v = v;
    past.touched = loose;
    for (auto &p : rub)
      for (int j = 0; j < 4; j++)
        if (p.w[j] != 0)
          past.touched[p.v[j]] = 1;
    each(n, [&](int64_t i) {
      v[i] = held[i] ? (x[i] - x0[i]) * (1 / h) : (x[i] - base[i]) * (1 / span[i]);
    });
    // Coming untangled is no motion of the cloth and leaves no speed. Nor does shrinking.
    if (!s.settle.empty() && !coming && !tangled)
      calmed(past.v);
    if (coming || tangled || rising() || newly)
      unhurried(past.v);
    let();
    return r;
  }
  // Who follows nothing has its way behind it: if it is held later on, that begins where it is then.
  void let() {
    for (int i = 0; i < c; i++)
      if (!held[i] && !(tie[i] > 0) && !(yield[i] > 0))
        goal[i] = x[i];
  }
  // Who is held is up to the scene. One who wasn't until now may have followed something softly, or was only slowed down: its way
  // begins where it is, too, and by the end of this frame it is there. Late on the old one it would creep.
  void hold() {
    for (int i = 0; i < c; i++) {
      const bool was = held[i];
      if (held[i] = !s.pinned.empty() && s.pinned[i]; !held[i])
        yield[i] = 0;
      else if (yield[i] > 0) // has given way, see pins()
        held[i] = 0;
      else if (!was)
        goal[i] = x[i];
    }
  }
  // The pieces whose rest shape has jumped. A solid is one, and what is sewn together.
  struct Flocks {
    int count = 0;
    std::vector<int> of; // of a point, -1: none
    std::vector<float> share; // of its piece's mass that can move
  };
  Flocks flocks() const {
    Flocks f;
    if (s.settle.empty())
      return f;
    std::vector<int> up(c), one(matter.empty() ? 0 : 1 + *std::max_element(matter.begin(), matter.end()), -1);
    std::iota(up.begin(), up.end(), 0);
    auto top = [&](int i) {
      while (up[i] != i)
        i = up[i] = up[up[i]];
      return i;
    };
    for (auto &t : s.sheet)
      up[top(t[0])] = top(t[1]), up[top(t[1])] = top(t[2]);
    for (auto [a, b] : s.seams)
      up[top(a)] = top(b);
    for (auto &k : s.struts)
      up[top(k.a)] = top(k.b);
    for (int i = 0; i < c && !one.empty(); i++)
      if (int &k = one[matter[i]]; matter[i])
        k < 0 ? k = i : up[top(i)] = top(k);
    std::vector<char> jumps(c); // a piece as a whole, whatever of it has jumped
    for (int i = 0; i < c; i++)
      jumps[top(i)] |= s.settle[i];
    std::vector<int> name(c, -1);
    std::vector<double> all;
    f.of.assign(c, -1), f.share.assign(c, 0);
    for (int i = 0; i < c; i++)
      if (jumps[top(i)]) {
        int &k = name[top(i)];
        if (k < 0)
          k = f.count++, all.push_back(0);
        f.of[i] = k, all[k] += held[i] ? 0 : mass[i];
      }
    for (int i = 0; i < c; i++)
      if (f.of[i] >= 0 && !held[i] && all[f.of[i]] > 0)
        f.share[i] = mass[i] / all[f.of[i]];
    return f;
  }
  // As the card does it, see flocks_ there: how the piece moves as a whole, and how each point does within it.
  void calmed(const std::vector<V3> &before) {
    const Flocks f = flocks();
    const double carried = largest(n, [&](int64_t i) { return held[i] ? norm(v[i]) : 0; });
    std::vector<std::array<V3, 3>> all(f.count);
    for (int i = 0; i < c; i++)
      if (f.of[i] >= 0 && !held[i]) {
        auto &a = all[f.of[i]];
        a[0] += before[i] * f.share[i], a[1] += urge(i, before[i]) * (h * f.share[i]), a[2] += v[i] * f.share[i];
      }
    each(c, [&](int64_t i) {
      if (f.of[i] < 0 || held[i])
        return;
      auto [was, push, to] = all[f.of[i]];
      v[i] = urged(was, push, to, carried) + urged(before[i] - was, urge(i, before[i]) * h - push, v[i] - to, carried);
    });
  }
  // m/s2, what pushes a point from outside.
  V3 urge(int i, V3 was) const {
    V3 a = s.gravity, f{};
    if (!field.empty())
      a += field[i];
    if (!thrust.empty())
      f += thrust[i];
    if (s.air > 0 && !breeze.empty())
      f += breeze[i] * ((gust - was) * h);
    return mass[i] > 0 ? a + f * (1 / mass[i]) : a;
  }
  // From `was` to `to`, but no faster than that push has made it, or the scene that carries it. What is too much is taken off on
  // the way back to how it would go by the push alone.
  static V3 urged(V3 was, V3 push, V3 to, double carried) {
    const double most = norm(was) + carried + norm(push);
    if (!(norm(to) > most))
      return to;
    const V3 alone = was + push, off = to - alone;
    const double all = dot(off, off), half = dot(alone, off), room = std::max(0., most * most - dot(alone, alone));
    return all > 0 ? alone + off * std::clamp((std::sqrt(half * half + all * room) - half) / all, 0., 1.) : to;
  }
  // No point is faster than it was, but by what carries it and by what pushes it from outside. A solid that was lifted out of another has gone
  // the way and keeps no speed along it, nor any that their dents give it when they spring back.
  std::vector<V3> exits;  // by solid, the way out it was given last, a unit vector. Empty: none was
  std::vector<int> late; // steps in which nothing has pushed it that way since
  bool rising() const { return !exits.empty(); }
  void unhurried(const std::vector<V3> &before) {
    const bool lifted = !matter.empty() && ((coming || tangled) && lift > 0 || rising());
    const size_t solids = lifted ? 1 + *std::max_element(matter.begin(), matter.end()) : 1;
    exits.resize(solids), late.resize(solids);
    std::vector<V3> pull(solids), was(solids), goes(solids); // the mean speeds of each, before and now
    std::vector<double> weighs(solids);
    for (int i = 0; i < c && lifted; i++)
      if (int k = matter[i]; k && !held[i]) {
        was[k] += before[i] * mass[i], goes[k] += v[i] * mass[i], weighs[k] += mass[i];
        if (strength[i] > 0)
          pull[k] += (lure[i] - origin[i]) * strength[i];
      }
    bool any = false;
    for (auto &[k, a] : shift)
      pull[k] = a;
    std::vector<V3> now(solids);
    for (size_t k = 1; k < solids; k++) {
      if (double l = norm(pull[k]); l > 0)
        exits[k] = pull[k] * (1 / l), late[k] = 0;
      if (!(norm(exits[k]) > 0) || !(weighs[k] > 0)) {
        exits[k] = {};
        continue;
      }
      was[k] = was[k] * (1 / weighs[k]), goes[k] = goes[k] * (1 / weighs[k]);
      double more = std::max(0., std::min(dot(goes[k] - was[k] - s.gravity * h, exits[k]), dot(goes[k], exits[k])));
      late[k] = more > 1e-3 ? 0 : late[k] + 1;
      now[k] = goes[k] - exits[k] * more;
      any |= late[k] < 4;
    }
    double carried = largest(n, [&](int64_t i) { return held[i] ? norm(v[i]) : 0; });
    each(c, [&](int64_t i) {
      if (held[i])
        return;
      int k = lifted ? matter[i] : 0;
      auto slow = [&](V3 a, double most) { return a * std::min(1., most / (norm(a) + 1e-30)); };
      if (k && norm(exits[k]) > 0)
        v[i] = now[k] + slow(v[i] - goes[k], norm(before[i] - was[k]));
      else if (coming || tangled || newly && past.touched[i]) // what starts too close goes apart, but isn't thrown
        v[i] = urged(before[i], urge(i, before[i]) * h, v[i], carried);
    });
    for (size_t k = 0; k < solids; k++)
      if (late[k] >= 4)
        exits[k] = {};
    if (!any)
      exits.clear(), late.clear();
  }

  // Most of the cloth is solved after a few rounds. What is left sits in a few
  // places that fold or where contacts change, and there it takes many. So these are
  // solved first, with all else at rest, and then comes the next round of the whole:
  // nonlinear elimination, Lanzkron, Rose and Wilkes 1996. A step still ends only
  // with a round of the whole that finds nothing to correct.
  bool spots() {
    // What a point could gain on its own says where: nine tenths of the sum, and
    // around that two rings of points that they pull on.
    std::vector<double> left(n);
    moving([&](int i) {
      double k = 0;
      entries(i, [&](int j, const M3 &b) { k += j == i ? b.m[0] + b.m[4] + b.m[8] : 0; });
      left[i] = k > 0 ? dot(grad[i], grad[i]) / k : 0;
    });
    double all = 0, sum = 0;
    for (int i : mover)
      all += left[i];
    auto id = mover;
    std::sort(id.begin(), id.end(), [&](int a, int b) { return left[a] > left[b] || left[a] == left[b] && a < b; });
    std::vector<char> in(n);
    std::vector<int> edge;
    for (int i : id) {
      if (sum >= .9 * all)
        break;
      sum += left[i], in[i] = 1, edge.push_back(i);
    }
    size_t count = edge.size(), most = mover.size() / 3; // more is hardly cheaper than the whole
    for (int ring = 0; ring < 2 && count < most; ring++) {
      std::vector<int> next;
      for (int i : edge)
        entries(i, [&](int j, const M3 &) {
          if (!held[j] && !in[j])
            in[j] = 1, next.push_back(j);
        });
      edge.swap(next), count += edge.size();
    }
    if (count >= most || !count)
      return false;
    auto held0 = held;
    auto goal0 = goal;
    auto pushing0 = pushing;
    double calm0 = calm, safe0 = safe, first0 = first, gained0 = gained, most0 = 0;
    int looks0 = looks;
    each(n, [&](int64_t i) {
      if (!in[i])
        held[i] = 1, goal[i] = x[i];
    });
    patchwork = &spot;
    for (int k = 0; k < 12; k++) {
      if (o.look)
        o.look();
      assemble();
      direction();
      double now = largest(n, [&](int64_t i) { return norm(d[i]); }) / h;
      most0 = std::max(most0, now);
      cover();
      limit();
      for (int k = 0; k < 4 && foresee(); k++)
        direction(true), cover(), limit();
      descend();
      r.local++;
      if (o.log)
        printf("  round of %zu points in %zu: correction %.3g m/s calm %.3g\n", count, id.size(), now, calm);
      if (now < std::max(o.speed, .03 * most0))
        break;
    }
    patchwork = &overall;
    held.swap(held0), goal.swap(goal0), pushing.swap(pushing0);
    calm = calm0, safe = safe0, first = first0, gained = gained0;
    if (looks != looks0) // pairs of points at rest were left out
      search(x, x), measure(x);
    return true;
  }
  int looks = 0; // searches so far

  void trace() {
    int w = 0, k = -1;
    for (int i = 0; i < c; i++)
      if (!held[i] && norm(d[i]) > norm(d[w]))
        w = i;
    for (size_t i = 0; i < pair.size(); i++)
      for (int j : pair[i].v)
        if (j == w && (k < 0 || near[i].d < near[k].d))
          k = i;
    printf("  round %d correction %.3g m/s at %d (%.3f %.3f %.3f) move (%.2g %.2g "
           "%.2g) allowed %.3g energy %.10g gap %.3g walls %d safe %.2g calm %.3g pass %d",
           r.newton, r.correction, w, x[w].x, x[w].y, x[w].z, d[w].x, d[w].y,
           d[w].z, allowed[w], energy(x), r.gap, r.walls, safe, calm, r.passes);
    if (k >= 0)
      printf(" nearest %d %d %d %d edges %d d %.3g reach %.3g w %.2f %.2f %.2f %.2f",
             pair[k].v[0], pair[k].v[1], pair[k].v[2], pair[k].v[3],
             pair[k].edges, near[k].d, pair[k].reach, near[k].w[0], near[k].w[1],
             near[k].w[2], near[k].w[3]);
    int g = 0;
    for (size_t i = 0; i < pair.size(); i++)
      if (near[i].d / pair[i].reach < near[g].d / pair[g].reach)
        g = i;
    V3 a, b;
    if (pair.size())
      printf(" | tightest %d %d %d %d edges %d body %g d %.3g reach %.3g fade %.3g",
             pair[g].v[0], pair[g].v[1], pair[g].v[2], pair[g].v[3],
             pair[g].edges, double(pair[g].body), near[g].d, pair[g].reach,
             fade(pair[g], x.data(), a, b));
    puts("");
  }

  void move(const std::vector<double> &t) {
    each(n, [&](int64_t i) {
      if (held[i] && t[i] == 1)
        x[i] = goal[i];
      else
        x[i] += d[i] * t[i];
    });
    measure(x);
  }

  // How far all points may go together, until the first pair really meets.
  double together() const {
    std::vector<double> all(n, 1), when(pair.size(), 1);
    each(pair.size(), [&](int64_t i) {
      auto &p = pair[i];
      bool cut = false;
      for (int v : p.v)
        cut |= allowed[v] < 1;
      if (cut)
        cloth::apart(p, x, d, all, spare(p, near[i].d), &when[i]);
    });
    return pair.empty() ? 1 : *std::min_element(when.begin(), when.end());
  }

  // Shorter steps until the energy falls. Either each point goes as far as it may,
  // or all go together, for which the direction is a descent. The first cuts at
  // planes between the pairs and stops cloth that turns on the skin long before it
  // meets it; the second waits for the slowest. The one that promises more is tried
  // first.
  void descend() {
    double e0 = energy(x), slope = 0, a = 1, last = e0;
    if (!std::isfinite(e0))
      throw std::runtime_error("the energy is not finite");
    std::vector<V3> from = x;
    double whole = sum(n, [&](int64_t i) { return dot(grad[i], d[i]); });
    double apiece = sum(n, [&](int64_t i) { return dot(grad[i], d[i]) * allowed[i]; });
    bool cut = largest(n, [&](int64_t i) { return 1 - allowed[i]; }) > 0;
    double share = cut ? together() : 1;
    bool first = !cut || apiece < whole * share;
    for (int way = first ? 0 : 1; way < 2; way++) {
      if (way)
        std::fill(allowed.begin(), allowed.end(), share);
      slope = way ? whole * share : apiece;
      bool good = false;
      a = 1;
      for (int k = 0; k < (way ? 40 : 3) && !good; k++) {
        a = k ? a / 2 : 1;
        each(n, [&](int64_t i) { x[i] = from[i] + d[i] * (allowed[i] * a); });
        last = energy(x);
        good = last <= e0 + 1e-4 * a * slope + 1e-14 * std::abs(e0);
      }
      if (good)
        break;
    }
    if (o.log && r.newton >= o.log)
      printf("    taken %.3g slope %.4g fall %.4g share %.3g %s\n", a, slope, energy(x) - e0, share, first ? "apiece" : "together");
    if (o.log && a < 1e-2) {
      // Is the gradient the derivative of the energy here?
      auto far = x;
      printf("  no descent, slope %.4g, differences", slope);
      for (double q : {1e-3, 1e-4, 1e-5, 1e-6}) {
        double e[2];
        for (int j = 0; j < 2; j++) {
          each(n, [&](int64_t i) { x[i] = from[i] + d[i] * (allowed[i] * (j ? -q : q)); });
          e[j] = energy(x);
        }
        printf(" %.4g (%.3g %.3g)", (e[0] - e[1]) / 2 / q, e[0] - e0, e[1] - e0);
      }
      puts("");
      x = far;
      energy(x);
    }
    near.swap(trial);
    trust(e0 - last, -whole / 2);
  }
};

template <class F> static void state(Solver::Self &e, F f) {
  f(e.shell.of), f(e.shell.w), f(e.shell.tri), f(e.shell.from), f(e.shell.fine), f(e.shell.born), f(e.shape);
  f(e.x), f(e.v), f(e.goal), f(e.held), f(e.yield), f(e.loose), f(e.fresh), f(e.lost), f(e.exits), f(e.late);
  f(e.past.x), f(e.past.v), f(e.past.a), f(e.past.touched);
  std::vector<double> one{e.past.h, e.clock, e.haul, e.curve0, 0, double(e.tangled), double(e.look), e.lift, e.depth0, double(e.early), e.fall.x, e.fall.y, e.fall.z};
  f(one);
  e.past.h = one[0], e.clock = one[1], e.haul = one[2], e.curve0 = one[3], e.lift = one[7], e.depth0 = one[8];
  e.tangled = one[5] != 0, e.look = one[6] != 0, e.early = one[9] != 0, e.fall = {one[10], one[11], one[12]};
  std::vector<V3> blow{e.gust};
  f(blow), blow.resize(1), e.gust = blow[0];
  std::vector<char> knot;
  for (auto &k : e.seam)
    knot.push_back(k.knot);
  f(knot);
  if (knot.size() != e.seam.size())
    throw std::runtime_error("a saved state of another scene");
  for (size_t i = 0; i < knot.size(); i++)
    e.seam[i].knot = knot[i];
  std::vector<std::array<int, 5>> name;
  std::vector<Solver::Self::Rub> part;
  for (auto &[k, p] : e.parting)
    name.push_back(k), part.push_back(p);
  f(e.firmer), f(e.pushing), f(e.onPath), f(e.home), f(e.alone);
  f(name), f(part), e.parting.clear();
  for (size_t i = 0; i < name.size(); i++)
    e.parting[name[i]] = part[i];
}
void Solver::save(std::ostream &o) const {
  auto put = [&](auto &a) {
    int64_t m = a.size();
    o.write((char *)&m, 8), o.write((char *)a.data(), m * sizeof(a[0]));
  };
  auto who = self->who();
  auto kept = self->kept();
  put(who), put(kept.cloth), put(kept.body), state(*self, put);
}
void Solver::load(std::istream &in) {
  auto &e = *self;
  auto get = [&](auto &a) {
    int64_t m = 0;
    in.read((char *)&m, 8);
    if (!in || m < 0 || m > 1 << 28)
      throw std::runtime_error("not a saved state");
    a.resize(m), in.read((char *)a.data(), m * sizeof(a[0]));
  };
  std::vector<int> who;
  get(who);
  const bool same = who == e.who();
  Self::Kept was, now = e.kept();
  get(was.cloth), get(was.body);
  if (same && (was.cloth.size() != now.cloth.size() || was.body.size() != now.body.size()))
    throw std::runtime_error("not a saved state");
  // Another body than the one this was saved with: its part stays as it is here, new.
  auto shell = e.shell;
  auto shape = e.shape;
  std::vector<V3> at(e.x.begin() + e.c, e.x.end()), to(e.goal.begin() + e.c, e.goal.end());
  state(e, get);
  if (!same && who.size() == 4 && who[0] == e.c && int(e.x.size()) >= e.c) {
    e.shell = shell, e.shape = shape;
    auto cut = [&](auto &q, auto fill) {
      if (!q.empty())
        q.resize(e.c), q.resize(e.c + at.size(), fill);
    };
    cut(e.x, V3{}), cut(e.goal, V3{}), cut(e.v, V3{}), cut(e.past.x, V3{}), cut(e.past.v, V3{}), cut(e.past.a, V3{});
    cut(e.held, 1), cut(e.yield, 0.), cut(e.loose, 0), cut(e.fresh, 0), cut(e.past.touched, 0);
    for (auto q : {&e.x, &e.past.x})
      if (!q->empty())
        std::copy(at.begin(), at.end(), q->begin() + e.c);
    std::copy(to.begin(), to.end(), e.goal.begin() + e.c);
    e.onPath.clear();
    std::erase_if(e.parting, [&](auto &p) { return p.second.v[0] >= e.c || p.second.v[1] >= e.c || p.second.v[2] >= e.c || p.second.v[3] >= e.c; });
  }
  if (!in || e.shell.fine.size() != e.s.body.size() || int(e.x.size()) != e.c + int(e.shell.of.size()) || int(e.home.size()) != e.c)
    throw std::runtime_error("a saved state of another scene");
  e.hold();
  // What was worked out for the surface that was there goes with it: in lies a new point would take the place of an old one, and an edge that is
  // measured by that never gets short enough, however often it is halved.
  e.shell.lies.clear(), e.poor.clear(), e.seamed.clear(), e.corners.clear();
  e.dress();
  e.begins = !same || !(e.clock > 0) || now.closer(was); // room is made then, as for what starts too close
  if (same)
    e.sides();
  // Else the new body may be where the cloth is: sortOut() looks.
}

void Solver::follow(Solver &from, const std::vector<int> &of, const std::vector<int> &thread, const std::vector<V3> &move) {
  Self &e = *self, &o = *from.self;
  const int body = o.n - o.c;
  auto take = [&](auto &q, const auto &old) {
    if (old.empty())
      return q.clear();
    q.resize(e.c + (int(old.size()) > o.c ? body : 0));
    for (int i = 0; i < int(q.size()); i++)
      q[i] = old[i < e.c ? of[i] : i - e.c + o.c];
  };
  e.shell = o.shell, e.shape = o.shape;
  take(e.x, o.x), take(e.v, o.v), take(e.goal, o.goal), take(e.held, o.held), take(e.yield, o.yield), take(e.loose, o.loose);
  take(e.fresh, o.fresh), take(e.lost, o.lost), e.exits = o.exits, e.late = o.late, take(e.firmer, o.firmer), take(e.onPath, o.onPath), take(e.home, o.home), take(e.alone, o.alone);
  take(e.past.x, o.past.x), take(e.past.v, o.past.v), take(e.past.a, o.past.a), take(e.past.touched, o.past.touched);
  for (auto q : {&e.x, &e.past.x})
    for (int i = 0; i < e.c && !q->empty(); i++)
      (*q)[i] += move[i];
  e.past.h = o.past.h, e.clock = o.clock, e.haul = o.haul, e.curve0 = o.curve0, e.lift = o.lift, e.depth0 = o.depth0, e.tangled = o.tangled, e.look = o.look, e.begins = o.begins, e.gust = o.gust, e.early = o.early, e.fall = o.fall;
  for (size_t i = 0; i < thread.size(); i++)
    e.seam[i] = [&, k = o.seam[thread[i]]]() mutable { return k.a = e.seam[i].a, k.b = e.seam[i].b, k; }();
  e.hold();
  e.parting.clear(), e.pushing.clear();
  e.dress(), e.sides();
#ifdef CARD
  e.takeCard(o);
#endif
}
std::vector<double> Solver::across(const std::vector<std::array<int, 2>> &side) {
  Self &e = *self;
  if (e.before.size() != 3 * e.el.size())
    e.before.assign(3 * e.el.size(), 0);
  if (!(e.h > 0))
    e.h = 1;
  e.average(e.x);
  std::vector<double> load(side.size());
  each(side.size(), [&](int64_t i) {
    auto [t, k] = side[i];
    auto &m = e.el[t];
    V3 f[2], p[2];
    double q[3], out[2] = {-m.b[k][0], -m.b[k][1]}, l = std::hypot(out[0], out[1]);
    e.strain(e.x, t, f, q);
    for (int a = 0; a < 2; a++) {
      double force = m.own[a] * q[a];
      for (int j : e.s.sheet[t])
        force += e.pull[j][a] / 3;
      p[a] = f[a] * (force / Self::lengthen(f[a])) + f[1 - a] * (m.shear * q[2]);
    }
    V3 all = (p[0] * out[0] + p[1] * out[1]) * (1 / l);
    load[i] = dot(all, f[0] * out[0] + f[1] * out[1]) > 0 ? norm(all) : 0;
  });
  return load;
}
std::vector<double> Solver::threads() const {
  std::vector<double> load;
  for (auto &k : self->seam) {
    double width = sqrt(self->covers(k.a) + self->covers(k.b));
    load.push_back(k.knot ? k.pull(norm(self->x[k.a] - self->x[k.b]), self->hold(k))[1] / width : 0);
  }
  return load;
}

Solver::Solver(const Scene &s, Options o) : self(new Self(s, o)) {}
std::vector<char> Solver::stillCut() { return self->stillCut(); }
double Solver::grown(int stuff) const {
  auto &s = self->s;
  std::vector<int> of(s.cloth, -1);
  for (auto &k : s.cells)
    for (int i : k.corner)
      of[i] = k.stuff;
  for (auto &k : s.hangs)
    for (int j = 0; j < 3; j++)
      of[k.v[j]] = of[k.v[3]];
  double now = 0, before = 0;
  for (size_t t = s.sheet.size() - s.skin; t < s.sheet.size(); t++)
    if (auto [a, b, d] = s.sheet[t]; of[a] == stuff) {
      auto room = [&](auto &x, V3 o) { return dot(x[a] - o, cross(x[b] - o, x[d] - o)); };
      now += room(self->x, self->x[0]), before += room(s.rest, s.rest[0]);
    }
  return now / before / std::pow(s.stuffs[stuff].shrink, 3);
}
Solver::~Solver() = default;
Report Solver::step(double h, const std::vector<V3> &t) {
  self->sortOut(h);
  return self->step(h, t);
}
const std::vector<V3> &Solver::position() const { return self->x; }
std::vector<Tri> Solver::skin() const {
  return {self->face.begin() + self->clothFaces, self->face.end()};
}
std::vector<V3> &Solver::velocity() { return self->v; }
V3 &Solver::wind() { return self->gust; }
V3 &Solver::gravity() { return self->s.gravity; }
double &Solver::air() { return self->s.air; }
std::vector<Load> &Solver::loads() { return self->s.loads; }
const char *Solver::beyond() const {
#ifdef CARD
  return self->beyond();
#else
  return "built without it";
#endif
}
Options &Solver::options() { return self->o; }
void Solver::anew() { self->handed.clear(); }
std::vector<char> &Solver::settle() { return self->s.settle; }
bool Solver::passes(int side, int a, int b) const {
  auto &q = *self;
  return side ? q.bits(q.lets.face, a) & 2 : q.facePasses(a, b) || q.inWeave(q.face[a], q.face[b]);
}
std::vector<V3> &Solver::field() { return self->field; }
} // namespace cloth
