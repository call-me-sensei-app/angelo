// SPDX-License-Identifier: MIT OR Apache-2.0
// Hair on the processor, and the C interface.
#include "lanes.h"
#include <atomic>
#define ADD(p, v) std::atomic_ref<int>(*(p)).fetch_add((v), std::memory_order_relaxed)
#define ADD2(p, a, b) (ADD(p, a), ADD((p) + 1, b))
#include "groomed.h"
#include "../gate.h"
#if defined CARD && !defined __APPLE__
#include "../card/cuda.h"
#endif
#include <chrono>
#include <map>
#include <memory>
#include <string>

using namespace hair;
using cloth::Team;
extern "C" void cloth_wrong(const char *); // api.cpp: what cloth_error says

namespace { class OnCard; }
struct hair_solver {
  std::unique_ptr<Groomed> g;
  std::shared_ptr<OnCard> card; // none: the processor
  std::string device = "cpu";
  std::unique_ptr<Team> team;
  int steps;
  int (*go_on)(void *);
  void *user;
};

namespace {
struct Stopped {};
constexpr float FULL = .01f; // hair and fur as they hang fill 1 to 5 hundredths
struct Did { int64_t unsolved = 0, rounds = 0; int through = 0; };

class Processor {
  Groomed &g;
  World &w;
  std::vector<int> sum;
  std::vector<float> cell;

public:
  explicit Processor(Groomed &g) : g(g), w(g.w) {}

  int cells() const { return w.nx * w.ny * w.nz; }
  void bounds(double seconds, int steps) {
    g.see();
    F3 middle; M3<float> facing;
    g.face(0, middle, facing);
    int tasks = std::max(1, w.blocks / 64 + 1);
    std::vector<std::pair<F3, F3>> box(tasks);
    std::vector<float> fast(tasks, 0);
    F3 mv = f3((g.fit[1].middle - g.fit[0].middle) * (1 / seconds));
    deal(tasks, 1, [&](int64_t t) {
      F3 lo{FLT_MAX, FLT_MAX, FLT_MAX}, hi = lo * -1.f;
      for (int h = (int)t * 64 * w.lanes; h < std::min(w.hairs, (int)(t + 1) * 64 * w.lanes); h++)
        for (int i = 0; i < w.count[h]; i++) {
          F3 y = facing * (get(w.x, w, h, i) - middle), v = get(w.v, w, h, i) - mv;
          for (int c = 0; c < 3; c++) lo[c] = std::min(lo[c], y[c]), hi[c] = std::max(hi[c], y[c]);
          fast[t] = std::max(fast[t], dot(v, v));
        }
      box[t] = {lo, hi};
    });
    F3 lo = box[0].first, hi = box[0].second;
    float v = 0;
    for (int t = 0; t < tasks; t++) {
      for (int c = 0; c < 3; c++) lo[c] = std::min(lo[c], box[t].first[c]), hi[c] = std::max(hi[c], box[t].second[c]);
      v = std::max(v, fast[t]);
    }
    float more = std::min(.5f, (std::sqrt(v) + 1) * (float)seconds) + 3 * w.gap;
    g.lattice(lo - F3{more, more, more}, hi + F3{more, more, more}, steps);
    g.see();
  }
  bool part(int steps, int i) { // before step i: are there new lists?
    if (i % g.each) return false;
    g.lists((float)i / steps, std::min(1.f, float(i + g.each) / steps)), g.see();
    return g.newBins;
  }
  void own() { // room for the volume here
    sum.resize(SUMS * (size_t)cells()), cell.resize(CELL * (size_t)cells());
    w.sum = sum.data(), w.cell = cell.data();
  }
  void volume() {
    deal(w.nz, 1, [&](int64_t k) { std::memset(sum.data() + SUMS * (size_t)k * w.nx * w.ny, 0, 4 * SUMS * (size_t)w.nx * w.ny); });
    deal(w.hairs, 32, [&](int64_t h) { lay(w, (int)h); });
    deal(w.nz, 1, [&](int64_t k) { for (int c = (int)k * w.nx * w.ny; c < (k + 1) * w.nx * w.ny; c++) settle(w, c); });
    deal(w.nz, 1, [&](int64_t k) { for (int c = (int)k * w.nx * w.ny; c < (k + 1) * w.nx * w.ny; c++) push(w, c); });
  }
  void time(double seconds, int steps, int i) {
    w.h = (float)(seconds / steps), w.at0 = (float)i / steps, w.at1 = (float)(i + 1) / steps;
    g.face(w.at0, w.middle0, w.facing0), g.face(w.at1, w.middle, w.facing);
  }
  float mean() const { // of the share of room that hair is used to
    double all = 0, length = 0;
    for (int h = 0; h < w.hairs; h++)
      for (int j = 1; j < w.count[h]; j++) { int p = place(w, h, j); all += double(w.usual[p]) * w.length[p], length += w.length[p]; }
    return float(all / length);
  }
  // What the drawn groom fills, so that it doesn't push as it lies, and how close it lies to bodies.
  void start() {
    bounds(1. / 24, 1), own(), part(1, 0);
    time(1. / 384, 1, 0);
    // The volume counts in whole numbers: a thin fibre in a large cell would be none. It is made thicker for as long as the shares are measured.
    double room = 0, places = 0;
    for (int h = 0; h < w.hairs; h++)
      for (int j = 1; j < w.count[h]; j++) { int p = place(w, h, j); room += double(w.room[p]) * w.spots[p], places += w.spots[p]; }
    double thick = std::max(1., .001 * places / room);
    for (auto &r : g.a.room) r = float(r * thick);
    for (int again = 0; again < 8; again++) {
      volume();
      deal(w.hairs, 32, [&](int64_t h) {
        for (int j = 1; j < w.count[h]; j++) {
          int p = place(w, (int)h, j);
          float share_ = 0, more = 0;
          F3 a = get(w.x, w, (int)h, j - 1), b = get(w.x, w, (int)h, j);
          for (int k = 0; k < w.spots[p]; k++) {
            int c; float f[3], t = (k + .5f) / w.spots[p];
            if (!eight(w, a * (1 - t) + b * t, &c, f)) continue;
            for (int e = 0; e < 8; e++) {
              const float *q = w.cell + CELL * (c + corner(w, e));
              float o[5];
              if (again) { int n = c + corner(w, e); soft(w, n % w.nx, n / w.nx % w.ny, n / w.nx / w.ny, o), more = std::max(more, o[0] / std::max(o[4] / std::max(o[0], 1e-9f), 1e-9f)); }
              share_ = std::max(share_, q[6]);
            }
          }
          w.usual[p] = again ? w.usual[p] * std::max(1.f, more) : share_;
        }
      });
      if (!again) w.common = std::max(1e-9f, mean());
    }
    // Far fewer hairs are drawn than grow. What is drawn stands for hair that fills at least FULL of the room that the groom takes.
    float share = mean(), more = std::max(1.f, float(FULL / (share / thick))) / float(thick);
    w.common = share * more;
    for (auto &r : g.a.room) r *= more;
    for (auto &u : g.a.usual) u *= 1.02f * more;
    deal(w.hairs, 32, [&](int64_t h) {
      for (int j = 1; j < w.count[h]; j++) {
        int p = place(w, (int)h, j);
        F3 a = get(w.x, w, (int)h, j - 1), b = get(w.x, w, (int)h, j);
        for (int k = 0; k < w.touchN[p]; k++) {
          float t = (k + 1.f) / w.touchN[p], *q = w.place + TOUCH * (w.touch[p] + k);
          Skin s;
          bool near = skin(w, a * (1 - t) + b * t, a * (1 - t) + b * t, s, nullptr, nullptr);
          q[3] = -1e30f, q[4] = 0, q[5] = near ? std::clamp(s.far, .1f * w.gap, w.gap) : w.gap;
        }
      }
    });
  }
  Did run(double seconds, int steps, int (*go_on)(void *), void *user) {
    bounds(seconds, steps), own();
    Did did;
    std::vector<int> rounds(w.blocks), bad(w.blocks);
    for (int i = 0; i < steps; i++) {
      if (go_on && !go_on(user)) throw Stopped{};
      time(seconds, steps, i), part(steps, i);
      deal(w.blocks, 4, [&](int64_t b) { begin(w, moves<F8>(w, (int)b, 0, 1)); });
      volume();
      deal(w.blocks, 1, [&](int64_t b) {
        int from = (int)b * w.lanes, to = std::min(w.hairs, from + w.lanes);
        for (int h = from; h < to; h++) {
          meet(w, h);
          int a = w.touch[place(w, h, 1)], z = place(w, h, w.count[h] - 1);
          for (int i = a; i < w.touch[z] + w.touchN[z]; i++) touch(w, i);
        }
        auto m = moves<F8>(w, (int)b, 0, 1);
        F8 far = {}, part = {};
        int k = 0;
        for (bool on = true; on && k < ROUNDS; k++) {
          for (int h = from; h < to; h++) weigh(w, h);
          far = sweep(m.s, F8{} + w.h, F8{} + w.loss, part);
          on = false;
          for (int l = 0; l < to - from; l++) on |= !(far[l] < w.enough);
        }
        finish(w, m, far);
        rounds[b] = k, bad[b] = 0;
        for (int l = 0; l < to - from; l++) bad[b] += !(far[l] < w.enough);
      });
      for (int b = 0; b < w.blocks; b++) did.rounds += rounds[b], did.unsolved += bad[b];
    }
    std::vector<int> in(w.hairs, 0);
    deal(w.hairs, 32, [&](int64_t h) {
      for (int j = 1; j < w.count[h]; j++) { Skin s; F3 x = get(w.x, w, (int)h, j); if (skin(w, x, x, s, nullptr, nullptr) && s.far < 0) in[h]++; }
    });
    did.through = std::accumulate(in.begin(), in.end(), 0);
    return did;
  }
};

#if defined CARD && !defined __APPLE__
// The same on a card: what a step needs lies there, the processor prepares each call and reads places and speeds back.
class OnCard {
  Groomed &g;
  card::Card gpu;
  struct Held { card::Ptr at = 0; size_t bytes = 0; };
  std::map<const void *, Held> held;
  Held sum, cell, tally, spare[7];
  bool dealt = false, listed = false;

  void store(Held &h, size_t bytes) { if (h.bytes < bytes) gpu.free(h.at), h.bytes = bytes * 5 / 4, h.at = gpu.room(h.bytes); }
  template <class V, class P> void give(const V &v, P &to, bool fill = true) {
    auto &h = held[&v];
    size_t bytes = v.size() * sizeof(v[0]);
    store(h, bytes);
    if (fill) gpu.up(h.at, v.data(), bytes);
    to = (P)h.at;
  }
  World view(bool all) {
    World w = g.w;
    auto &a = g.a;
    give(a.off, w.off, all), give(a.count, w.count, all), give(a.countf, w.countf, all), give(a.length, w.length, all), give(a.weight, w.weight, all), give(a.mass, w.mass, all);
    give(a.bend, w.bend, all), give(a.rest, w.rest, all), give(a.stay, w.stay, all), give(a.home, w.home, all), give(a.touch, w.touch, all), give(a.touchN, w.touchN, all), give(a.of, w.of, all);
    give(a.spots, w.spots, all), give(a.room, w.room, all), give(a.usual, w.usual, all), give(a.skin, w.skin, all), give(a.tri, w.tri, all), give(a.rim, w.rim, all);
    give(a.x, w.x, all), give(a.v, w.v, all), give(a.q, w.q, all), give(a.spin, w.spin, all), give(a.pull, w.pull, all), give(a.place, w.place, all), give(a.near, w.near, all);
    give(a.old, w.old, false), give(a.was, w.was, false), give(a.target, w.target, false), give(a.force, w.force, false), give(a.firm, w.firm, false);
    give(a.work, w.work, false), give(a.slow, w.slow, false), give(a.slope, w.slope, false);
    give(a.field, w.field), give(a.breeze, w.breeze), give(a.root[0], w.root0), give(a.root[1], w.root1), give(a.turn[0], w.turn0), give(a.turn[1], w.turn1);
    give(a.body[0], w.body0), give(a.body[1], w.body1);
    return w;
  }
  std::vector<Floats *> moving() { return {&g.a.x, &g.a.v, &g.a.q, &g.a.spin, &g.a.pull, &g.a.place, &g.a.near}; }
  void copy(bool back) {
    int k = 0;
    for (auto *p : moving()) {
      auto &h = held[p];
      auto &s = spare[k++];
      size_t n = p->size();
      store(s, 4 * n);
      gpu.launch("keep_", int((n + 255) / 256), 256, back ? h.at : s.at, back ? s.at : h.at, (unsigned long long)n);
    }
  }

public:
  OnCard(Groomed &g, int which, const std::function<void()> &look) : g(g) { gpu.start(which, look, hair_kernels); }
  Did run(Processor &here, double seconds, int steps, int (*go_on)(void *), void *user) {
    card::Card::Turn turn(gpu);
    here.bounds(seconds, steps);
    World w = view(!dealt);
    dealt = true;
    size_t cells = here.cells();
    store(sum, 4 * SUMS * cells), store(cell, 4 * CELL * cells), store(tally, 64);
    w.sum = (int *)sum.at, w.cell = (float *)cell.at, w.tally = (int *)tally.at;
    copy(false);
    try {
      gpu.zero(tally.at, 16);
      int hairs = w.hairs, some = w.lanes * 4;
      auto each = [&](const char *name) { gpu.launch(name, (hairs + some - 1) / some, some, w); };
      for (int i = 0; i < steps; i++) {
        if (go_on && !go_on(user)) throw Stopped{};
        here.time(seconds, steps, i);
        auto &s = g.w;
        w.h = s.h, w.at0 = s.at0, w.at1 = s.at1, w.middle0 = s.middle0, w.facing0 = s.facing0, w.middle = s.middle, w.facing = s.facing;
        if (here.part(steps, i) || !listed || !i) {
          bool fill = !listed || g.newBins;
          give(g.a.binFirst, w.binFirst, fill), give(g.a.binTri, w.binTri, fill), listed = true;
          w.bx = s.bx, w.by = s.by, w.bz = s.bz, w.blow = s.blow, w.bdx = s.bdx;
        }
        gpu.zero(sum.at, SUMS * cells);
        each("begin_"), each("lay_"), gpu.run("settle_", (int)cells, w), gpu.run("push_", (int)cells, w), each("meet_");
        gpu.launch("touch_", (w.touches + 255) / 256, 256, w), each("solve_");
      }
      each("look_");
      int told[3];
      gpu.down(told, tally.at, 12);
      gpu.down(g.a.x.data(), held[&g.a.x].at, 4 * g.a.x.size()), gpu.down(g.a.v.data(), held[&g.a.v].at, 4 * g.a.v.size());
      for (float f : g.a.x) if (!std::isfinite(f)) throw std::runtime_error("The hair can't be solved: a place is no longer a number.");
      return {told[1], told[0], told[2]};
    } catch (...) {
      listed = false, copy(true), gpu.wait();
      throw;
    }
  }
  void fetch() { // all that moves, for a saved state
    if (!dealt) return;
    card::Card::Turn turn(gpu);
    for (auto *p : moving()) gpu.down(p->data(), held[p].at, 4 * p->size());
  }
  void changed() { dealt = listed = false; }
};
#endif

template <class T> T whole(const T *p, const char *what) {
  T a{};
  if (!p || p->size < sizeof(size_t) || p->size > 4096) throw std::runtime_error(std::string(what) + ": size isn't set");
  for (size_t i = sizeof(T); i < p->size; i++) if (((const char *)p)[i]) throw std::runtime_error(std::string(what) + ": asks for something that this version doesn't have");
  std::memcpy(&a, p, std::min(p->size, sizeof(T)));
  return a;
}
void finite(const double *p, size_t n, const char *what, double least = -1e300) {
  for (size_t i = 0; p && i < n; i++)
    if (!(p[i] >= least && p[i] < 1e300)) throw std::runtime_error(std::string(what) + (std::isfinite(p[i]) ? " is too small" : " is not a number"));
}
template <class F> int guarded(F f) {
  try { f(); return CLOTH_OK; }
  catch (Stopped) { cloth_wrong("stopped"); return CLOTH_STOPPED; }
  catch (std::bad_alloc &) { cloth_wrong("not enough memory"); }
  catch (std::exception &e) { cloth_wrong(e.what()); }
  catch (...) { cloth_wrong("unknown error"); }
  return CLOTH_FAILED;
}
std::vector<Floats *> state(Arrays &a) {
  return {&a.x, &a.v, &a.q, &a.spin, &a.pull, &a.place, &a.near, &a.root[1], &a.turn[1], &a.body[1]};
}
} // namespace

hair_solver *hair_new(const hair_scene *scene, const hair_options *options) {
  Outside while_;
  std::unique_ptr<hair_solver> s;
  return guarded([&] {
    s = std::make_unique<hair_solver>();
    auto c = whole(scene, "scene");
    auto o = options ? whole(options, "options") : hair_options{};
    if (c.hairs < 1 || !c.first || !c.point) throw std::runtime_error("There is no hair.");
    if (c.first[0] != 0 || c.first[c.hairs] != c.points) throw std::runtime_error("first: has to go from 0 to the number of points");
    for (int h = 0; h < c.hairs; h++) if (c.first[h + 1] - c.first[h] < 2 || c.first[h + 1] - c.first[h] > 4096) throw std::runtime_error("A hair needs two points at least and 4096 at most.");
    finite(c.point, 3 * (size_t)c.points, "point"), finite(c.body, 3 * (size_t)c.body_points, "body");
    finite(c.thick, c.points, "thick", 1e-3), finite(c.stands_for, c.hairs, "stands_for", 0), finite(c.stay, c.points, "stay", 0);
    if (!(c.fibre.diameter > 1e-6 && c.fibre.diameter < .1)) throw std::runtime_error("fibre: a diameter in metres is needed");
    if (c.body_triangles > 1 << 24) throw std::runtime_error("The bodies have more than 16 million triangles.");
    for (int i = 0; i < 3 * c.body_triangles; i++) if (c.body_triangle[i] < 0 || c.body_triangle[i] >= c.body_points) throw std::runtime_error("body_triangle: there is no such point");
    for (int h = 0; h < c.hairs; h++)
      for (int i = c.first[h] + 1; i < c.first[h + 1]; i++)
        if (!(size(d3(c.point + 3 * i) - d3(c.point + 3 * i - 3)) > 1e-7)) throw std::runtime_error("Two points of a hair lie at one place.");
    int which = -1;
    std::string why = "no card";
#if defined CARD && !defined __APPLE__
    auto cards = card::cards();
    auto called = [](int n) { return n ? "cuda:" + std::to_string(n) : "cuda"; };
    std::string want = o.device ? o.device : cards.empty() ? "cpu" : called(cards[0].first); // as cloth: an old card may be before it
    for (auto &[n, name] : cards) if (want == called(n)) which = n;
#else
    std::string want = o.device ? o.device : "cpu";
#endif
    if (o.device && want != "cpu" && which < 0) throw std::runtime_error("There is no " + want + " that hair can run on.");
    s->team = std::make_unique<Team>(o.threads > 0 ? o.threads : Team::processors());
    s->steps = o.steps, s->go_on = o.go_on, s->user = o.user;
    Team::Use use(s->team.get());
    s->g = std::make_unique<Groomed>(c, which < 0 ? (int)LANES : 32);
    double most = 0;
    for (int h = 0; h < c.hairs; h++) {
      double l = 0;
      for (int i = c.first[h] + 1; i < c.first[h + 1]; i++) l += size(d3(c.point + 3 * i) - d3(c.point + 3 * i - 3));
      most = std::max(most, l);
    }
    s->g->w.enough = (float)(o.tolerance ? o.tolerance : std::max(.01 * s->g->w.gap, 5e-5 * most));
    s->g->w.lost = std::max(10 * s->g->w.enough, (float)(.002 * most));
    Processor(*s->g).start();
#if defined CARD && !defined __APPLE__
    auto look = [&s] { if (s->go_on && !s->go_on(s->user)) throw Stopped{}; };
    if (which >= 0) s->card = std::make_shared<OnCard>(*s->g, which, look), s->device = want;
#endif
  }) == CLOTH_OK ? s.release() : nullptr;
}
int hair_step(hair_solver *s, const hair_motion *motion, hair_report *report) {
  Outside while_;
  return guarded([&] {
    auto began = std::chrono::steady_clock::now();
    auto m = whole(motion, "motion");
    auto &g = *s->g;
    if (!(m.seconds > 0)) throw std::runtime_error("seconds: has to be more than 0");
    finite(m.root, 3 * (size_t)g.hairs, "root"), finite(m.turn, 4 * (size_t)g.hairs, "turn"), finite(m.pull, 3 * (size_t)g.points, "pull"), finite(m.breeze, 3 * (size_t)g.points, "breeze");
    finite(m.body, g.a.body[0].size(), "body"), finite(m.gravity, 3, "gravity"), finite(m.wind, 3, "wind");
    Team::Use use(s->team.get());
    Arrays before; // back to it if this fails
    if (!s->card) before = g.a;
    std::vector<Floats> ends = {g.a.root[1], g.a.turn[1], g.a.body[1]};
    auto fit = g.fit[1];
    int steps = std::max({1, s->steps, (int)std::ceil(m.seconds * 384 - 1e-6)});
    Did did;
    try {
      g.move(m);
      Processor here(g);
#if defined CARD && !defined __APPLE__
      if (s->card) did = s->card->run(here, m.seconds, steps, s->go_on, s->user);
      else
#endif
      did = here.run(m.seconds, steps, s->go_on, s->user);
      for (float f : g.a.x) if (!std::isfinite(f)) throw std::runtime_error("The hair can't be solved: a place is no longer a number.");
    } catch (...) {
      if (!s->card) g.a = std::move(before), g.built.clear();
      g.a.root[1] = ends[0], g.a.turn[1] = ends[1], g.a.body[1] = ends[2], g.fit[1] = fit;
      throw;
    }
    if (report) {
      hair_report r{};
      r.size = report->size, r.steps = steps, r.unsolved = (int)std::min<int64_t>(did.unsolved, INT_MAX), r.through = did.through;
      r.rounds = double(did.rounds) / steps / (s->card ? g.hairs : g.w.blocks);
      r.seconds = std::chrono::duration<double>(std::chrono::steady_clock::now() - began).count();
      std::memcpy(report, &r, std::min(report->size, sizeof r));
    }
  });
}
void hair_read(const hair_solver *s, double *x, double *v) {
  auto &g = *s->g;
  for (int h = 0; h < g.hairs; h++) {
    int b = g.slot[h] / g.lanes, l = g.slot[h] % g.lanes;
    for (int i = g.first[h]; i < g.first[h + 1]; i++)
      for (int c = 0; c < 3; c++) {
        if (x) x[3 * i + c] = g.row(g.a.x, 3, g.a.off[b] + i - g.first[h], l, c);
        if (v) v[3 * i + c] = g.row(g.a.v, 3, g.a.off[b] + i - g.first[h], l, c);
      }
  }
}
size_t hair_save(const hair_solver *s, void *to, size_t room) {
  size_t size = 0;
  guarded([&] {
    size_t n = sizeof(Fit);
    auto all = state(s->g->a);
    for (auto *p : all) n += 8 + 4 * p->size();
    if (to && room >= n) {
#if defined CARD && !defined __APPLE__
      if (s->card) s->card->fetch();
#endif
      char *q = (char *)to;
      std::memcpy(q, &s->g->fit[1], sizeof(Fit)), q += sizeof(Fit);
      for (auto *p : all) { uint64_t k = p->size(); std::memcpy(q, &k, 8), std::memcpy(q + 8, p->data(), 4 * k), q += 8 + 4 * k; }
    }
    size = n;
  });
  return size;
}
int hair_load(hair_solver *s, const void *from, size_t bytes) {
  Outside while_;
  return guarded([&] {
    if (bytes != hair_save(s, nullptr, 0)) throw std::runtime_error("This state is of another groom.");
    const char *q = (const char *)from + sizeof(Fit);
    for (auto *p : state(s->g->a)) { uint64_t k; std::memcpy(&k, q, 8); if (k != p->size()) throw std::runtime_error("This state is of another groom."); q += 8 + 4 * k; }
    q = (const char *)from;
    std::memcpy(&s->g->fit[1], q, sizeof(Fit)), q += sizeof(Fit);
    for (auto *p : state(s->g->a)) std::memcpy(p->data(), q + 8, 4 * p->size()), q += 8 + 4 * p->size();
#if defined CARD && !defined __APPLE__
    if (s->card) s->card->changed();
#endif
  });
}
const char *hair_device(const hair_solver *s) { return s->device.c_str(); }
void hair_free(hair_solver *s) { delete s; }
