// SPDX-License-Identifier: MIT OR Apache-2.0
// The plain C interface over the solver.
#include "../include/physika_cloth.h"
#include "cloth.h"
#include "count.h"
#include "gate.h"
#include "part.h"
#include "solid.h"
#ifdef CARD
#ifdef __APPLE__
#include "card/apple.h"
#else
#include "card/cuda.h"
#endif
#endif
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <sstream>

using namespace cloth;

struct cloth_solver {
  Scene scene, now;      // the caller's with the insides of its solids, and what is left of it for the solver
  int points = 0;        // the caller's cloth points, the first of the scene's
  std::vector<int> close; // to each point inside a solid the next of its skin
  Parting parts{scene};
  Options options;
  std::unique_ptr<Solver> solver;
  std::vector<V3> path; // where held points and bodies are
  int steps;
  std::unique_ptr<Team> team;
  int card = 0; // to use, 0: none
  std::string device;
  bool count;
  int (*go_on)(void *);
  void *user;
};

namespace {
thread_local char wrong[2000]; // without memory of its own, or there would be no word about too little of it
void say(const char *text) noexcept { std::snprintf(wrong, sizeof wrong, "%s", text); }
struct Stopped {};

// All of the caller's struct that it knows of, the rest zero.
template <class T> T whole(const T *p, const char *what) {
  T a{};
  if (!p || p->size < sizeof(size_t) || p->size > 4096)
    throw std::runtime_error(std::string(what) + ": size isn't set");
  if (p->size > sizeof(T)) // a newer caller: what isn't known here must not be asked for
    for (size_t i = sizeof(T); i < p->size; i++)
      if (((const char *)p)[i])
        throw std::runtime_error(std::string(what) + ": asks for something that this version doesn't have");
  std::memcpy(&a, p, std::min(p->size, sizeof(T)));
  return a;
}
void finite(const double *p, size_t n, const char *what, double least = -1e300) {
  for (size_t i = 0; i < n; i++)
    if (!std::isfinite(p[i]) || p[i] < least)
      throw std::runtime_error(std::string(what) + (std::isfinite(p[i]) ? " is too small" : " is not a number"));
}
void inside(const int *p, size_t n, int end, const char *what) {
  for (size_t i = 0; i < n; i++)
    if (p[i] < 0 || p[i] >= end)
      throw std::runtime_error(std::string(what) + ": there is no such number");
}
std::vector<V3> points(const double *p, size_t n, const char *what) {
  if (n && !p)
    throw std::runtime_error(std::string(what) + " is missing");
  finite(p, 3 * n, what);
  std::vector<V3> x(n);
  for (size_t i = 0; i < n; i++)
    x[i] = {p[3 * i], p[3 * i + 1], p[3 * i + 2]};
  return x;
}
std::vector<Tri> triangles(const int *p, size_t n, int end, const char *what, bool slim = false) {
  if (n && !p)
    throw std::runtime_error(std::string(what) + " are missing");
  inside(p, 3 * n, end, what);
  std::vector<Tri> t(n);
  for (size_t i = 0; i < n; i++) {
    t[i] = {p[3 * i], p[3 * i + 1], p[3 * i + 2]};
    if (!slim && (t[i][0] == t[i][1] || t[i][1] == t[i][2] || t[i][2] == t[i][0]))
      throw std::runtime_error(std::string(what) + ": two corners in one point");
  }
  return t;
}
std::vector<double> numbers(const double *p, size_t n, const char *what, double least) {
  if (!p)
    return {};
  finite(p, n, what, least);
  return {p, p + n};
}

// cloth_scene::times.
std::vector<V3> stiffer(const double *p, size_t triangles) {
  finite(p, 3 * triangles, "times", 0);
  for (size_t i = 0; i < triangles; i++)
    if (!(p[3 * i] > 0))
      throw std::runtime_error("times: threads have to hold something");
  return points(p, triangles, "times");
}

std::vector<std::pair<int, std::string>> cards() {
#ifdef CARD
  return card::cards();
#else
  return {};
#endif
}
std::string trouble() {
#if defined CARD && !defined __APPLE__
  return card::trouble();
#else
  return "";
#endif
}
#ifdef __APPLE__
const std::string kind = "metal";
#else
const std::string kind = "cuda";
#endif
// A fabric that weighs nothing and holds nothing: its triangles are where a net of points and struts touches.
bool net(const cloth_fabric &f) { return f.density == 0 && f.warp == 0 && f.weft == 0 && f.shear == 0 && f.bend_warp == 0 && f.bend_weft == 0 && f.thickness > 0; }
std::string called(int card) { return card > 1 ? kind + ":" + std::to_string(card - 1) : card ? kind : "cpu"; }

template <class F> int guarded(F f) {
  try {
    f();
    return CLOTH_OK;
  } catch (Stopped) {
    say("stopped");
    return CLOTH_STOPPED;
  } catch (std::bad_alloc &) {
    say("not enough memory");
  } catch (std::exception &e) {
    say(e.what());
  } catch (...) {
    say("unknown error");
  }
  return CLOTH_FAILED;
}

// The solver for what is left of the scene, with the same loads. Returns the last one.
std::unique_ptr<Solver> build(cloth_solver &a) {
  auto of = a.parts.of;
  a.now = a.parts.scene();
  auto &s = a.now;
  auto old = std::move(a.solver);
  a.solver = std::make_unique<Solver>(s, a.options);
  if (!old)
    return old;
  auto &q = *a.solver;
  q.options() = old->options(), q.wind() = old->wind(), q.loads() = old->loads();
  q.gravity() = old->gravity(), q.air() = old->air();
  if (!old->field().empty())
    for (int i : a.parts.one)
      q.field().push_back(old->field()[of[i]]);
  if (!old->settle().empty())
    for (int i : a.parts.one)
      q.settle().push_back(old->settle()[of[i]]);
  return old;
}
// Something has given way: the cloth goes on without it.
void rebuild(cloth_solver &a) {
  auto of = a.parts.of, thread = a.parts.thread;
  auto old = build(a);
  std::vector<int> from, seam, times(old->position().size());
  for (int i : a.parts.one)
    from.push_back(of[i]), times[of[i]]++;
  for (int i : a.parts.thread)
    seam.push_back(std::find(thread.begin(), thread.end(), i) - thread.begin());
  // The two sides of a tear start a twentieth of the cloth's thickness from where they were one, away from each other:
  // each towards its own cloth as seen from the middle of all of it, which also holds where the cloth is folded there.
  std::vector<V3> mid(from.size()), all(times.size()), move(from.size());
  std::vector<int> n(from.size());
  for (auto &t : a.now.sheet)
    for (int k : t)
      for (int j : t)
        mid[k] += old->position()[from[j]], n[k]++;
  double thin = 1;
  for (auto &f : a.now.fabrics)
    thin = std::min(thin, f.thickness);
  for (size_t i = 0; i < from.size(); i++)
    all[from[i]] += mid[i] = mid[i] * (1. / n[i]);
  for (size_t i = 0; i < from.size(); i++)
    if (int k = times[from[i]]; k > 1 && !(!a.now.pinned.empty() && a.now.pinned[i])) {
      V3 to = mid[i] - all[from[i]] * (1. / k);
      move[i] = to * (ajar * thin / (norm(to) + 1e-30));
    }
  a.solver->follow(*old, from, seam, move);
}

void make(cloth_solver &a, const cloth_scene &q, const cloth_options &o) {
  auto there = cards();
  if (o.device && *o.device) {
    std::string name = o.device;
    for (auto &[k, what] : there)
      if (name == called(k + 1))
        a.card = k + 1;
    if (!a.card && name != "cpu")
      throw std::runtime_error("no device " + name);
  } else if (!there.empty())
    a.card = there[0].first + 1;
  if (q.points <= 0 || q.triangles < 0 || !q.triangles && !q.mass || q.fabrics + q.solids <= 0 || q.fabrics < 0 || q.solids < 0 || q.seams < 0 || q.struts < 0 || q.body_points < 0 ||
      q.body_triangles < 0 || q.fabrics && !q.fabric || q.solids && (!q.solid || !q.solid_of))
    throw std::runtime_error("a scene needs cloth points, triangles and a fabric");
  size_t c = q.points, m = q.triangles;
  Scene &s = a.scene;
  s.cloth = a.points = c;
  s.rest = points(q.rest, c, "rest");
  if (q.start)
    s.start = points(q.start, c, "start");
  s.sheet = triangles(q.triangle, m, c, "cloth triangles", true);
  if (q.grain)
    s.grain = points(q.grain, m, "grain");
  else
    s.grain.assign(m, {1, 0, 0});
  int nets = 0;
  for (int i = 0; i < q.fabrics; i++) {
    cloth_fabric f = q.fabric[i];
    finite(&f.density, sizeof(f) / 8, "fabric", 0);
    if (net(f)) {
      Fabric k;
      k.density = k.warp = k.weft = k.shear = k.bendWarp = k.bendWeft = 0;
      k.friction = f.friction, k.thickness = f.thickness, k.drag = f.drag, k.grip = f.grip > 0 ? f.grip : 1;
      s.fabrics.push_back(k), nets++;
      continue;
    }
    if (!(f.density > 0) || !(f.warp > 0) || !(f.weft > 0) || !(f.thickness > 0))
      throw std::runtime_error("a fabric needs weight, thickness and stiffness along both threads");
    Fabric k;
    k.density = f.density, k.warp = f.warp, k.weft = f.weft, k.shear = f.shear;
    k.bendWarp = f.bend_warp, k.bendWeft = f.bend_weft, k.flat = f.flat != 0, k.friction = f.friction;
    k.thickness = f.thickness, k.drag = f.drag, k.damping = f.damping;
    k.grip = f.grip > 0 ? f.grip : 1;
    k.linearity = f.linearity > 0 ? f.linearity : 1, k.load = f.load > 0 ? f.load : 490;
    s.fabrics.push_back(k);
  }
  if (q.solid_of) {
    s.fabric.assign(m, 0);
    for (size_t i = 0; i < m; i++) {
      int k = q.solid_of[i], f = q.fabric_of ? q.fabric_of[i] : 0;
      if (k < -1 || k >= q.solids || k < 0 && (f < 0 || f >= q.fabrics))
        throw std::runtime_error("solid_of, fabric_of: there is no such number");
      s.fabric[i] = k < 0 ? f : q.fabrics + k;
    }
  } else if (q.fabric_of)
    inside(q.fabric_of, m, q.fabrics, "fabric_of"), s.fabric.assign(q.fabric_of, q.fabric_of + m);
  for (int i = 0; i < q.solids; i++) {
    cloth_solid f = q.solid[i];
    finite(&f.density, sizeof(f) / 8, "solid", 0);
    if (!(f.thickness > 0))
      throw std::runtime_error("a solid's skin needs a thickness");
    s.stuffs.push_back({f.density, f.young, f.poisson ? f.poisson : cloth::Stuff().poisson, f.damping, f.size});
    Fabric k;
    k.warp = k.weft = k.shear = 0, k.friction = f.friction, k.thickness = f.thickness, k.drag = f.drag, k.grip = f.grip > 0 ? f.grip : 1;
    s.fabrics.push_back(k);
  }
  s.mass = numbers(q.mass, c, "mass", 0), s.drag = numbers(q.drag, c, "drag", 0), s.calm = numbers(q.hold_damping, c, "hold_damping", 0);
  // Cloth first, then nets, then the skins of solids.
  auto kind = [&](size_t t) { return q.solid_of && q.solid_of[t] >= 0 ? 2 : nets && net(q.fabric[q.fabric_of ? q.fabric_of[t] : 0]) ? 1 : 0; };
  std::vector<char> weighs(c);
  for (size_t t = 0; t < m; t++) {
    auto [i, j, k] = s.sheet[t];
    if (kind(t) != 1 && (i == j || j == k || k == i))
      throw std::runtime_error("cloth triangles: two corners in one point");
    if (kind(t) != 1)
      weighs[i] = weighs[j] = weighs[k] = 1;
    s.net += kind(t) == 1;
  }
  if (q.same) {
    inside(q.same, c, c, "same"), s.exact = true;
    if (!q.solids) // these fill it themselves
      s.weld.assign(q.same, q.same + c);
    for (size_t i = 0; i < c; i++) {
      if (q.solids && q.same[i] != int(i))
        throw std::runtime_error("same: no two points can be one beside solids");
      if (q.same[q.same[i]] != q.same[i])
        throw std::runtime_error("same: point " + std::to_string(i) + " is one with a point that is one with another");
      if (q.same[i] != int(i) && weighs[i])
        throw std::runtime_error("same: point " + std::to_string(i) + " has triangles of its own");
    }
    for (size_t i = 0; i < c; i++)
      weighs[i] = weighs[q.same[i]];
  }
  for (size_t i = 0; i < c; i++)
    if (!weighs[i] && !(q.mass && q.mass[i] > 0) && !(q.hold && q.hold[i] < 0))
      throw std::runtime_error("mass: point " + std::to_string(i) + " weighs nothing. No cloth or solid has it, so it needs a mass");
  const size_t kinds = s.fabrics.size();
  if (q.between)
    finite(q.between, kinds * kinds, "between"), s.between.assign(q.between, q.between + kinds * kinds);
  for (size_t i = 0; i < kinds && q.between; i++)
    for (size_t j = 0; j < i; j++)
      if (q.between[i * kinds + j] != q.between[j * kinds + i])
        throw std::runtime_error("between: not the same both ways");
  if (q.away)
    finite(q.away, 2 * kinds, "away", 0);
  for (size_t i = 0; i < kinds && q.away; i++) {
    s.away.push_back({q.away[2 * i], q.away[2 * i + 1]});
    if (!(q.away[2 * i] > 0) || q.away[2 * i + 1] > 1)
      throw std::runtime_error("away: above 0 m, and a share up to 1");
  }
  s.shrink = numbers(q.shrink, m, "shrink", 1e-3);
  if (q.times)
    s.times = stiffer(q.times, m);
  s.blown = numbers(q.blown, m, "blown", 0);
  if (q.hold) {
    finite(q.hold, c, "hold");
    s.pinned.resize(c), s.tie.resize(c);
    for (size_t i = 0; i < c; i++)
      s.pinned[i] = q.hold[i] < 0, s.tie[i] = std::max(0., q.hold[i]);
  }
  if (q.ghost) {
    s.ghost.assign(q.ghost, q.ghost + m);
    for (char k : s.ghost)
      if (k & ~7)
        throw std::runtime_error("ghost: 0 to 7");
  }
  auto two = [&](const int *p, size_t n, const char *what) {
    if (n && !p)
      throw std::runtime_error(std::string(what) + " are missing");
    inside(p, 2 * n, c, what);
    for (size_t i = 0; i < n; i++)
      if (p[2 * i] == p[2 * i + 1])
        throw std::runtime_error(std::string(what) + ": both ends in one point");
  };
  two(q.seam, q.seams, "seams"), two(q.strut, q.struts, "struts");
  for (int i = 0; i < q.seams; i++) {
    s.seams.push_back({q.seam[2 * i], q.seam[2 * i + 1]});
    for (int k : s.seams.back())
      if (nets && !weighs[k])
        throw std::runtime_error("seams: point " + std::to_string(k) + " is of a net. Struts hold that");
  }
  if (q.seam_force) {
    s.thread.assign(q.seam_force, q.seam_force + q.seams);
    for (double f : s.thread)
      if (!(f >= 0))
        throw std::runtime_error("seam_force: below zero");
  }
  auto pull = numbers(q.strut_pull, q.struts, "strut_pull", 0), push = numbers(q.strut_push, q.struts, "strut_push", 0),
       length = numbers(q.strut_length, q.struts, "strut_length", 0), damping = numbers(q.strut_damping, q.struts, "strut_damping", 0);
  for (int i = 0; i < q.struts; i++) {
    int j = q.strut[2 * i], k = q.strut[2 * i + 1];
    s.struts.push_back({j, k, length.empty() ? norm(s.rest[j] - s.rest[k]) : length[i], pull.empty() ? 0 : pull[i],
                        push.empty() ? 0 : push[i], damping.empty() ? 0 : damping[i]});
  }
  auto body = points(q.body, q.body_points, "body");
  s.rest.insert(s.rest.end(), body.begin(), body.end());
  s.body = triangles(q.body_triangle, q.body_triangles, q.body_points, "body triangles");
  for (auto &t : s.body)
    for (int &k : t)
      k += c;
  if (!(s.body.empty() == body.empty()))
    throw std::runtime_error("a body needs points and triangles");
  s.grip = numbers(q.body_friction, q.body_points, "body_friction", 0);
  if (!s.grip.empty() && std::count(s.grip.begin(), s.grip.end(), s.grip[0]) == int64_t(s.grip.size()))
    s.bodyFriction = s.grip[0], s.grip.clear();
  finite(&q.body_thickness, 1, "body_thickness", 0);
  s.bodyThickness = q.body_thickness, s.bodyNumber = q.body_number;
  s.layer = numbers(q.body_layer, q.body_points, "body_layer", q.body_thickness);

  a.parts.hold = numbers(q.hold_break, c, "hold_break", 0);
  if (q.solids || s.net) { // skins come after the cloth, and then what is in them
    std::vector<int> order(m), stuff;
    std::iota(order.begin(), order.end(), 0);
    std::stable_sort(order.begin(), order.end(), [&](int a, int b) { return kind(a) < kind(b); });
    auto sort = [&](auto &v) {
      if (v.empty())
        return;
      auto old = v;
      for (size_t i = 0; i < m; i++)
        v[i] = old[order[i]];
    };
    sort(s.sheet), sort(s.fabric), sort(s.grain), sort(s.shrink), sort(s.times), sort(s.blown), sort(s.ghost);
    for (int t : order)
      if (kind(t) == 2)
        stuff.push_back(q.solid_of[t]);
    if (!s.shrink.empty()) {
      auto of = s.shrink.end() - stuff.size();
      for (size_t i = 0; i < stuff.size(); i++)
        s.stuffs[stuff[i]].shrink = of[i];
      for (size_t i = 0; i < stuff.size(); i++)
        if (s.stuffs[stuff[i]].shrink != of[i])
          throw std::runtime_error("shrink: a solid has one size all over");
    }
    s.skin = stuff.size();
    if (q.solids)
      fill(s, stuff);
    for (auto v : {&s.mass, &s.drag, &s.calm})
      if (!v->empty()) {
        if (v == &s.drag) // what is in a solid keeps that of its skin's fabric
          for (auto &k : s.cells)
            for (int i : k.corner)
              v->resize(std::max<size_t>(v->size(), i + 1)), (*v)[i] = s.fabrics[q.fabrics + k.stuff].drag;
        v->resize(s.cloth);
      }
    if (!a.parts.hold.empty())
      a.parts.hold.resize(s.cloth);
  }
  a.path = s.rest;
  std::copy(s.start.begin(), s.start.end(), a.path.begin());
  a.steps = std::max(0, o.steps);
  // Below some 200 points a thread they wait for each other longer than they work.
  a.team = std::make_unique<Team>(std::min<int>(o.threads > 0 ? o.threads : Team::processors(), 1 + a.path.size() / 200));
  a.count = o.count != 0, a.go_on = o.go_on, a.user = o.user;
  a.parts.seam = numbers(q.seam_break, q.seams, "seam_break", 0);
  a.parts.strut = numbers(q.strut_break, q.struts, "strut_break", 0), a.parts.start();
  if (a.go_on)
    a.options.look = [&a] {
      if (!a.go_on(a.user))
        throw Stopped{};
    };
  Team::Use use(a.team.get());
  build(a);
  if (auto what = a.solver->beyond(); a.card && what)
    throw std::runtime_error(std::string("the card can't do this yet: ") + what);
  a.device = called(a.card);
}

struct Motion { double seconds; const std::vector<V3> &from, &to; };
void go(cloth_solver &a, Motion m, cloth_report &r) {
  const int card = a.card;
  a.device = called(card);
  // On the processor longer steps lose what a landing does to the folds: measured in cloth-new.md,
  // "Steps". The card cuts a frame by itself, but no more than 1/24 s at once.
  int least = std::max(1., std::ceil(m.seconds * (card ? 24 : 384) - 1e-6)), steps = card ? least : a.steps ? a.steps : least;
  // Nothing carries more than it can at the end of a step: the most loaded gives way where the step starts, and the
  // step is done again. The card first goes back to a quarter of 1/24 s, so that it isn't long before its time.
  auto part = [&](auto &again, double from, double to) -> void {
    auto x = m.to;
    for (size_t i = 0; i < x.size(); i++)
      x[i] = m.from[i] + (m.to[i] - m.from[i]) * to;
    for (;;) {
      auto &q = *a.solver;
      std::stringstream was;
      if (a.parts.any())
        q.save(was);
      q.options().card = card, q.options().steps = std::ceil(a.steps * (to - from) - 1e-6);
      auto k = q.step(m.seconds * (to - from), a.parts.pick(x));
      if (!k.arrived)
        throw std::runtime_error("a body or a held point could not reach its place");
      auto had = a.parts.gone;
      if (!a.parts.any() || !a.parts.yield(q, a.now, x)) {
        r.steps += k.parts, r.unsolved += std::max(k.unfinished, int(!k.solved)), r.gap = std::min(r.gap, k.gap);
        return;
      }
      q.load(was);
      if (card && (to - from) * m.seconds > 1. / 95) {
        a.parts.gone = had;
        return again(again, from, (from + to) / 2), again(again, (from + to) / 2, to);
      }
      rebuild(a);
    }
  };
  a.solver->anew();
  for (int j = 0; j < steps; j++)
    part(part, double(j) / steps, double(j + 1) / steps);
  auto &q = a.solver;
  for (int i = 0; i < a.now.cloth; i++)
    if (!std::isfinite(dot(q->position()[i], q->position()[i])))
      throw std::runtime_error("the cloth ran away");
}

// A field is known where the skin is. What is in a solid feels that of the nearest place of it.
std::vector<V3> inner(cloth_solver &a, std::vector<V3> f) {
  auto &s = a.scene;
  if (a.close.empty() && s.cloth > a.points) {
    std::vector<int> of(s.cloth, -1); // stuff
    for (auto &e : s.hangs)
      for (int k : e.v)
        of[k] = -2;
    for (auto &e : s.cells)
      for (int k : e.corner)
        of[k] = e.stuff;
    for (auto &e : s.hangs)
      for (int k = 0; k < 3; k++)
        of[e.v[k]] = of[e.v[3]];
    a.close.resize(s.cloth - a.points);
    each(a.close.size(), [&](int64_t i) {
      double least = 1e300;
      for (int k = 0; k < a.points; k++)
        if (V3 d = s.rest[k] - s.rest[a.points + i]; of[k] == of[a.points + i] && dot(d, d) < least)
          least = dot(d, d), a.close[i] = k;
    }, 1);
  }
  for (int k : a.close)
    f.push_back(f[k]);
  return f;
}

void step(cloth_solver &a, const cloth_motion &m, cloth_report *report) {
  auto t0 = std::chrono::steady_clock::now();
  size_t c = a.scene.cloth, n = a.path.size(), given = a.points;
  finite(&m.seconds, 1, "seconds", 0), finite(m.gravity, 3, "gravity"), finite(m.wind, 3, "wind");
  finite(&m.air, 1, "air", 0);
  if (m.presses < 0 || m.presses > 1 && (!m.press || m.presses != int(a.scene.fabrics.size() - a.scene.stuffs.size())))
    throw std::runtime_error("presses: one, or one a fabric");
  std::vector<Load> loads(std::max(1, m.presses));
  for (size_t i = 0; i < loads.size() && m.press; i++) {
    auto &k = m.press[i];
    finite(k.push, 3, "push"), finite(&k.pressure, 1, "pressure"), finite(&k.gas, 1, "gas", 0), finite(&k.filling, 1, "filling"), finite(&k.more, 1, "more");
    loads[i] = {{k.push[0], k.push[1], k.push[2]}, k.pressure, k.gas, k.filling, k.more};
  }
  if (loads.size() > 1)
    loads.resize(a.scene.fabrics.size()); // nothing presses on solids
  if (!(m.seconds > 0))
    throw std::runtime_error("seconds: a step takes time");
  auto to = a.path;
  if (m.target)
    for (size_t i = 0; i < given; i++)
      if (!a.scene.pinned.empty() && a.scene.pinned[i] || !a.scene.tie.empty() && a.scene.tie[i] > 0)
        finite(m.target + 3 * i, 3, "target"), to[i] = {m.target[3 * i], m.target[3 * i + 1], m.target[3 * i + 2]};
  if (m.body) {
    auto b = points(m.body, n - c, "body");
    std::copy(b.begin(), b.end(), to.begin() + c);
  }
  Team::Use use(a.team.get());
  std::ostringstream was;
  a.solver->save(was);
  auto back = [&, gone = a.parts.gone] {
    if (gone != a.parts.gone)
      a.parts.gone = gone, build(a);
    std::istringstream in(was.str());
    a.solver->load(in);
  };
  cloth_report r{}, none{};
  none.gap = 1e9;
  try {
    Solver &q = *a.solver;
    q.wind() = {m.wind[0], m.wind[1], m.wind[2]}, q.loads() = loads;
    q.gravity() = {m.gravity[0], m.gravity[1], m.gravity[2]};
    q.air() = m.air, q.settle() = {};
    if (m.settle) { // corners inside a solid go with the skin that is next to them
      std::vector<V3> all(given);
      for (size_t i = 0; i < given; i++)
        all[i].x = m.settle[i] != 0;
      for (V3 a : a.parts.pick(inner(a, all)))
        q.settle().push_back(a.x > 0);
    }
    q.field() = {};
    if (m.pull)
      q.field() = a.parts.pick(inner(a, points(m.pull, given, "pull")));
    go(a, {m.seconds, a.path, to}, r = none);
  } catch (...) {
    back();
    throw;
  }
  a.path = to;
  for (size_t i = 0; i < c; i++) // who follows nothing is where it is
    if (!(!a.scene.pinned.empty() && a.scene.pinned[i]) && !(!a.scene.tie.empty() && a.scene.tie[i] > 0))
      a.path[i] = a.solver->position()[a.parts.of[i]];
  if (!report)
    return;
  r.crossed = r.through = -1;
  if (a.count) {
    auto x = a.parts.pick(to);
    std::copy_n(a.solver->position().begin(), a.now.cloth, x.begin());
    auto all = crossed(x, a.now.sheet, a.now.body, [&](int side, int f, int g) { return a.solver->passes(side, f, g); });
    r.crossed = all[0], r.through = all[1];
  }
  r.parted = std::count(a.parts.gone.begin(), a.parts.gone.end(), 1);
  r.seconds = std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count();
  r.size = std::min(report->size, sizeof r);
  std::memcpy(report, &r, r.size);
}
} // namespace

extern "C" {
cloth_solver *cloth_new(const cloth_scene *scene, const cloth_options *options) {
  Outside while_;
  std::unique_ptr<cloth_solver> a;
  int got = guarded([&] { a = std::make_unique<cloth_solver>(), make(*a, whole(scene, "scene"), options ? whole(options, "options") : cloth_options{}); });
  return got == CLOTH_OK ? a.release() : nullptr;
}
int cloth_step(cloth_solver *a, const cloth_motion *m, cloth_report *r) {
  Outside while_;
  return guarded([&] {
    if (r && r->size < sizeof(size_t))
      throw std::runtime_error("report: size isn't set");
    step(*a, whole(m, "motion"), r);
  });
}
void cloth_read(const cloth_solver *a, double *x, double *v) {
  for (int i = 0; i < a->points; i++) {
    int k = a->parts.of[i];
    if (x)
      std::memcpy(x + 3 * i, &a->solver->position()[k], sizeof(V3));
    if (v)
      std::memcpy(v + 3 * i, &a->solver->velocity()[k], sizeof(V3));
  }
}
// How a saved state is laid out. 2: the points lie along a curve; in an older one they would land in the wrong places.
// 6: with how far apart things kept. 8: with where the room around a body gave way.
constexpr int64_t LAYOUT = 0x68746f6c63000008;
size_t cloth_save(const cloth_solver *a, void *to, size_t room) {
  size_t size = 0;
  guarded([&] {
    std::ostringstream o;
    int64_t head[4] = {LAYOUT, int64_t(a->path.size()), a->scene.bodyNumber, int64_t(a->parts.gone.size())}; // LAYOUT first: older versions refuse it, too
    o.write((const char *)head, sizeof head), o.write((const char *)a->path.data(), a->path.size() * sizeof(V3));
    o.write(a->parts.gone.data(), a->parts.gone.size()), o.write((const char *)a->parts.of.data(), a->parts.of.size() * sizeof(int));
    a->solver->save(o);
    auto s = o.str();
    size = s.size();
    if (to && room >= size)
      std::memcpy(to, s.data(), size);
  });
  return size;
}
int cloth_load(cloth_solver *a, const void *from, size_t bytes) {
  Outside while_;
  return guarded([&] {
    int64_t head[4];
    size_t c = a->scene.cloth;
    if (!from || bytes < sizeof head)
      throw std::runtime_error("not a saved state");
    std::memcpy(head, from, sizeof head);
    if (head[0] != LAYOUT) // of which the last three bytes count
      throw std::runtime_error(head[0] >> 24 == LAYOUT >> 24 ? "a saved state of another version" : "not a saved state");
    if (head[1] < int64_t(c) || head[1] > int64_t((bytes - sizeof head) / sizeof(V3)))
      throw std::runtime_error("not a saved state");
    const char *path = (const char *)from + sizeof head, *rest = path + head[1] * sizeof(V3);
    if (head[3] != int64_t(a->parts.gone.size()) || head[3] > (const char *)from + bytes - rest)
      throw std::runtime_error("a saved state of another scene");
    std::vector<char> gone(rest, rest + head[3]), had = a->parts.gone;
    rest += head[3];
    // The points of a state are in the solver's order, which hangs on the shape at rest that it was made with.
    std::vector<int> of(c), stood = a->parts.of;
    if ((const char *)from + bytes - rest < int64_t(c * sizeof(int)))
      throw std::runtime_error("a saved state of another scene");
    std::memcpy(of.data(), rest, c * sizeof(int)), rest += c * sizeof(int);
    std::istringstream in(std::string(rest, (const char *)from + bytes - rest));
    std::ostringstream before;
    a->solver->save(before);
    auto with = [&](const std::vector<char> &gone, const std::vector<int> &of) {
      if (gone != a->parts.gone || of != a->parts.of)
        a->parts.gone = gone, a->parts.rank = of, build(*a);
    };
    try {
      with(gone, of), a->solver->load(in);
    } catch (...) {
      with(had, stood);
      std::istringstream back(before.str());
      a->solver->load(back);
      throw;
    }
    bool same = head[2] == a->scene.bodyNumber && head[1] == int64_t(a->path.size()); // or else the body is where the scene has it
    std::memcpy(a->path.data(), path, (same ? a->path.size() : c) * sizeof(V3));
  });
}
int cloth_tangled(cloth_solver *a, unsigned char *point) {
  Outside while_;
  int many = -1;
  guarded([&] {
    auto is = a->solver->stillCut();
    int got = 0;
    for (int i = 0; i < a->points; i++) {
      const bool yes = is[a->parts.of[i]];
      got += yes;
      if (point)
        point[i] = yes;
    }
    many = got;
  });
  return many;
}
void cloth_gate_expect(int more) {
  std::lock_guard l(gate.m);
  gate.in += more, gate.c.notify_all();
}
void cloth_gate_worker(void) { Gate::ours = true; }
void cloth_gate_open(void) {
  std::lock_guard l(gate.m);
  gate.shut = false, gate.in += gate.waiting, gate.waiting = 0, gate.turn++, gate.c.notify_all();
}
int cloth_gate_shut(double seconds) {
  std::unique_lock l(gate.m);
  gate.shut = true, gate.c.notify_all();
  return gate.c.wait_for(l, std::chrono::duration<double>(seconds), [] { return gate.in == 0; });
}
long long cloth_gate_turn(void) {
  std::lock_guard l(gate.m);
  return gate.turn;
}
void cloth_gate_rest(long long turn, double seconds) {
  std::unique_lock l(gate.m);
  gate.leave();
  gate.c.wait_for(l, std::chrono::duration<double>(seconds), [&] { return gate.turn != turn || gate.shut; });
  gate.come(l);
}
void cloth_gate_pause(double seconds) {
  std::unique_lock l(gate.m);
  gate.leave(), gate.waiting++;
  if (!gate.c.wait_for(l, std::chrono::duration<double>(seconds), [was = gate.turn] { return gate.turn != was; }))
    gate.waiting--, gate.in++;
}
void cloth_gate_last(const int *flag) {
  std::unique_lock l(gate.m);
  gate.leave();
  gate.c.wait(l, [&] { return *(const volatile int *)flag == 2; });
  gate.in++;
}
int cloth_going(void *flag) { return *(const volatile int *)flag == 1; }
double cloth_volume(const cloth_solver *a, int solid) {
  double is = -1;
  guarded([&] {
    if (solid < 0 || solid >= int(a->scene.stuffs.size()))
      throw std::runtime_error("volume: there is no such solid");
    is = a->solver->grown(solid);
  });
  return is;
}
void cloth_free(cloth_solver *a) { delete a; }
int cloth_cuts(const cloth_scene *scene) {
  int cuts = -1;
  guarded([&] {
    auto q = whole(scene, "scene");
    if (q.points <= 0 || q.triangles <= 0 || q.fabrics <= 0 || !q.fabric)
      throw std::runtime_error("a scene needs cloth points, triangles and a fabric");
    auto x = points(q.rest, q.points, "rest");
    auto sheet = triangles(q.triangle, q.triangles, q.points, "cloth triangles", true);
    if (q.fabric_of)
      inside(q.fabric_of, q.triangles, q.fabrics, "fabric_of");
    // Cells against the length at which this fabric bends under its own weight, the middle one by area. Measured
    // with cotton: cells of 1.3 such lengths show its folds, of 2.4 they don't (cloth-fast.md).
    auto times = q.times ? stiffer(q.times, q.triangles) : std::vector<V3>{};
    std::vector<std::pair<double, double>> by;
    double all = 0, sum = 0;
    for (int i = 0; i < q.triangles; i++) {
      auto &t = sheet[i];
      auto &f = q.fabric[q.fabric_of ? q.fabric_of[i] : 0];
      double area = norm(cross(x[t[1]] - x[t[0]], x[t[2]] - x[t[0]])) / 2, l = std::cbrt((f.bend_warp + f.bend_weft) / 2 * (times.empty() ? 1 : times[i].z) / (f.density * 9.81));
      if (area > 0 && l > 0 && std::isfinite(l))
        by.push_back({std::log2(std::sqrt(2 * area) / (1.25 * l)), area}), all += area;
    }
    std::sort(by.begin(), by.end());
    cuts = 0;
    for (auto [times, area] : by)
      if ((sum += area) >= all / 2) {
        cuts = std::max(0L, std::lround(times));
        break;
      }
    // A tent would never end.
    while (cuts && std::ldexp(q.triangles, 2 * cuts) > 1e5)
      cuts--;
  });
  return cuts;
}
int cloth_crossed(const double *position, int count, const int *triangle, int triangles, const int *other, int others) {
  Outside while_;
  int pairs = -1;
  guarded([&] {
    auto x = points(position, count, "position");
    auto sheet = ::triangles(triangle, triangles, count, "triangles");
    auto skin = (other && others > 0) ? ::triangles(other, others, count, "other triangles") : std::vector<Tri>{};
    auto res = crossed(x, sheet, skin);
    pairs = (other && others > 0) ? res[1] : res[0];
  });
  return pairs;
}
int cloth_full(int points, const double *position, int triangles, const int *triangle, unsigned char *full, double *volume) {
  int many = -1;
  guarded([&] {
    if (points <= 0 || triangles < 0 || !full || !volume)
      throw std::runtime_error("full: a mesh and room for the answer, please");
    Lids lids(::points(position, points, "position"), ::triangles(triangle, triangles, points, "triangles", true), false);
    std::copy(lids.full.begin(), lids.full.end(), full), *volume = lids.volume;
    many = std::count(lids.full.begin(), lids.full.end(), 1);
  });
  return many;
}
extern "C" void cloth_wrong(const char *text) { say(text); } // for hair.cpp
const char *cloth_error(void) { return wrong; }
const char *cloth_version(void) { return "5"; }
const char *cloth_device(const cloth_solver *a) { return a->device.c_str(); }
const char *cloth_devices(void) {
  const char *all = "cpu\tthe processor\n";
  guarded([&] {
    static const std::string known = [] {
      std::string s;
      for (auto &[k, name] : cards())
        s += called(k + 1) + "\t" + name + "\n";
      return s + "cpu\tthe processor\n";
    }();
    all = known.c_str();
  });
  return all;
}
int cloth_preparing(void) {
#if defined CARD && !defined __APPLE__
  return card::Making::waited();
#else
  return 0;
#endif
}
void cloth_leave(void) {
#if defined CARD && !defined __APPLE__
  guarded([] { card::Making::rest(); });
#endif
}
const char *cloth_trouble(void) {
  const char *why = "";
  guarded([&] {
    static const std::string what = trouble();
    why = what.c_str();
  });
  return why;
}
}
