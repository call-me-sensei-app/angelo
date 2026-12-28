// Ferns and climbers of New Zealand. All lengths are metres. Ported from nature/new-zealand-ferns.js.
#include "nature/forms.hpp"
#include "nature/parts.hpp"

namespace treegen {

using std::abs, std::cos, std::max, std::min, std::pow, std::sin, std::sqrt;

namespace {

// A midrib in the upright plane of azimuth a: `spine`. Its slope follows angle(s), which may pass any number of turns,
// so the same line draws arches and croziers.
struct MidribStyle {
  double sway = 0, ground = 0.04;
  int steps = 28;
};
class Midrib {
 public:
  template <typename Angle>
  Midrib(const V3& root, double a, double length, const Angle& angle, const MidribStyle& style = {})
      : side(-sin(a), 0, cos(a)), length(length), root_(root), forward_(polar(a)), sway_(style.sway),
        steps_(style.steps), x_(size_t(steps_) + 1), y_(x_), slope_(x_) {
    for (size_t i = 1; i <= size_t(steps_); i++) {
      double q = angle((double(i) - 0.5) / steps_);
      // A frond that reaches the ground levels out and rests on it.
      if (q < 0 && q > -1.6) q = max(q, min(0.06, -6 * (root.y + y_[i - 1] - style.ground) / length));
      slope_[i] = float(q);
      x_[i] = float(x_[i - 1] + cos(q) * length / steps_);
      y_[i] = float(y_[i - 1] + sin(q) * length / steps_);
    }
    slope_[0] = slope_[1];
  }

  V3 point(double s) const {
    const double f = clamp(s) * steps_;
    const size_t i = size_t(min(steps_ - 1, int(f)));
    const double drift = sway_ * length * s * s;
    return root_ + forward_ * between(x_, i, f - double(i)) + upward * between(y_, i, f - double(i)) + side * drift;
  }
  V3 tangent(double s) const {
    const double q = pitch(s);
    return forward_ * cos(q) + upward * sin(q);
  }
  // The upper face of an arching frond looks along this.
  V3 normal(double s) const {
    const double q = pitch(s);
    return forward_ * -sin(q) + upward * cos(q);
  }

  const V3 side;
  const double length;

 private:
  static double between(const std::vector<float>& list, size_t i, double t) {
    return list[i] + (double(list[i + 1]) - list[i]) * t;
  }
  double pitch(double s) const {
    const double f = clamp(s) * steps_ + 0.5;
    const size_t i = size_t(min(steps_ - 1, int(f)));
    return between(slope_, i, min(1.0, f - double(i)));
  }

  V3 root_, forward_;
  double sway_;
  int steps_;
  std::vector<float> x_, y_, slope_;
};

double blunt(double t, double) { return sqrt(max(0.0, 1 - pow(t, 4))) * min(1.0, 0.5 + 4 * t); }
double attached(double t, double) { return pow(1 - pow(t, 3), 0.8) * (1 + 0.35 * pow(1 - t, 6)); }

bool isOdd(double x) { return std::fmod(rounded(x), 2) != 0; }

// One flat division of a frond, attached at `at`, growing along d with face n.
struct LeafletStyle {
  int rows = 4, cols = 2, tile = 1;
  double droop = 0.1, curve = 0, fold = 0.2;
  std::function<double(double, double)> shape = blunt;  // (t, x): the width as a share
  double wave = 0, waves = 4, light = 0.86;
  std::function<Colour(double, double, const Colour&)> paint{};  // (t, x, colour)
};
void addLeaflet(Brush& b, const V3& at, const V3& d, const V3& n, double length, double half, const Colour& colour,
                const LeafletStyle& o = {}) {
  const V3 side = d.cross(n);
  b.patch(o.rows, o.cols, o.tile, [&](double u, double t) -> Brush::Dot {
    const double x = 2 * u - 1, w = half * max(0.03, o.shape(t, x));
    const double height = o.fold * abs(x) * w - o.droop * length * t * t +
                          (o.wave != 0 ? o.wave * half * x * sin(o.waves * tau * t + at.x * 90) : 0);
    V3 place = at + d * (length * t) + side * (x * w + o.curve * length * t * t) + n * height;
    place.y = max(0.002, place.y);
    const Colour tint = colour * (o.light + (1.12 - o.light) * t - 0.07 * abs(x));
    return {place, o.paint ? o.paint(t, x, tint) : tint};
  });
}

// A tapered stalk along a midrib.
void addStalk(Brush& b, const Midrib& line, double from, double to, const Colour& colour, SweepStyle style = {}) {
  style.rows = style.rows.value_or(12);
  style.cols = style.cols.value_or(5);
  b.sweep([&](double t) { return line.point(t); }, [&](double t) { return from + (to - from) * t; }, colour, style);
}

// Where a division of a frond is attached.
struct Seat {
  double u;  // how far along the rank
  int side, k;
  V3 at, along, normal;
};
// Two ranks of divisions between two places of the midrib. The pitch leans them forward: an angle, or one for each u.
template <typename Pitch, typename Draw>
void visitRanks(const Midrib& line, int pairs, double start, double end, const Pitch& pitch, const Draw& draw,
                double stagger = 0.22) {
  for (int k = 0; k < pairs; k++)
    for (const int side : {-1, 1}) {
      const double u = (k + 0.5 + stagger * side) / pairs, s = start + (end - start) * u;
      double q;
      if constexpr (std::is_invocable_v<Pitch, double>) q = pitch(u);
      else q = pitch;
      draw(Seat{u, side, k, line.point(s), line.side * (side * cos(q)) + line.tangent(s) * sin(q), line.normal(s)});
    }
}

// A crozier: a stalk that winds up towards the crown in a tightening spiral.
struct KoruStyle {
  double lean = 1.3, turns = 2.1;
  int scales = 0;
  Colour scale{};
};
Midrib addKoru(Brush& b, const V3& root, double a, double height, double r, double thick, const Colour& colour,
               const KoruStyle& o) {
  const double length = height + r * o.turns * PI, split = height / length;
  const Midrib line(root, a, length, [&](double s) {
    return s < split ? o.lean + 0.12 * (s / split)
                     : o.lean + 0.12 + o.turns * tau * (1 - sqrt(max(0.0, 1 - (s - split) / (1 - split))));
  }, {.steps = 90});
  b.sweep([&](double t) { return line.point(t); },
          [&](double t) { return t < split ? thick : thick * (1 - 0.62 * (t - split) / (1 - split)); }, colour,
          {.rows = 44, .cols = 6,
           .paint = [](double t, double, const Colour& c, const V3&) { return c * (0.82 + 0.22 * t); }});
  for (int i = 0; i < o.scales; i++) {
    const double s = 0.04 + 0.9 * pow(double(i) / o.scales, 0.8), q = i * golden;
    const V3 n = line.normal(s);
    V3 d = line.side * cos(q) + n * sin(q);
    if (s > split && sin(q) > 0) d += n * (-1.4 * sin(q));
    d = (d + line.tangent(s) * 0.7).normalized();
    V3 face = line.side.cross(d);
    if (face.lengthSq() < 0.02) face = n;
    addLeaflet(b, line.point(s), d, face.normalized(), thick * (2 + b.rng()), thick * 0.3, o.scale,
               {.rows = 1, .cols = 1, .tile = 0});
  }
  return line;
}

// A short trunk with the ribs of old fronds.
void addTrunk(Brush& b, double height, double r, double taper, int rows, double depth, const Colour& wood) {
  b.sweep([&](double t) { return upward * (height * t); }, [&](double t) { return r - taper * t; }, wood,
          {.rows = rows, .cols = 12, .sculpt = [&](const V3& place, const V3& centre, double t, double a) {
            return centre.lerp(place, 1 + depth * cos(5 * a + rounded(t * rows) * PI));
          }});
}

// Crown fern. A neat shuttlecock on a short trunk, with a ring of croziers inside.
void crown(Brush& b) {
  const Colour &base = b.base, &accent = b.accent, wood("#4a3626"), rib = base.lerp(Colour("#c3c47c"), 0.6);
  addTrunk(b, 0.13 * 1.05, 0.05, 0.008, 10, 0.16, wood);
  for (int i = 0; i < 40; i++) {
    const double a = i * golden;
    addLeaflet(b, polar(a, 0.042, 0.02 + 0.115 * (i / 40.0)), polar(a, 0.65, 0.75), polar(a, -0.75, 0.65), 0.035,
               0.005, b.varied(wood, 0.6), {.rows = 1, .tile = 0});
  }
  for (int i = 0; i < b.count; i++) {
    const double outer = 1 - (i + 0.5) / b.count, a = b.phase + i * golden;
    const double length = (0.88 + 0.1 * b.random()) * (0.9 + 0.14 * outer);
    const double from = 1.42 - 0.38 * outer, to = 0.72 - 1.02 * outer + 0.12 * b.random();
    const Midrib line(polar(a, 0.03, 0.12), a, length, [&](double s) { return from + (to - from) * pow(s, 1.5); },
                      {.sway = 0.05 * b.random()});
    const Colour fresh = base.lerp(accent, 0.45 * (1 - outer) + 0.1 * b.rng()), green = b.varied(fresh, 0.4);
    addStalk(b, line, 0.0048, 0.001, rib);
    visitRanks(line, 44, 0.05, 0.995, [](double u) { return 0.16 + 0.55 * u * u; }, [&](const Seat& s) {
      const double size = 0.092 * min(1.0, 0.13 + 1.55 * s.u) * pow(1 - pow(s.u, 3.4), 0.85) + 0.006;
      addLeaflet(b, s.at, s.along, s.normal, size, 0.0112 * (1 - 0.3 * s.u), green,
                 {.droop = 0.07, .curve = -0.09 * s.side, .fold = 0.12, .shape = attached, .light = 0.88});
    });
  }
  // Young fronds stand upright in the middle. Their tips are still rolled.
  for (int i = 0; i < 8; i++) {
    const double a = b.phase + 0.4 + i * tau / 8, h = 0.56 + 0.17 * b.rng();
    const Midrib line = addKoru(b, polar(a, 0.025, 0.12), a, h, 0.029, 0.0085, accent.lerp(Colour("#d2d97e"), 0.35),
                                {.lean = 1.27 + 0.05 * b.random(), .turns = 1.7, .scales = 14,
                                 .scale = Colour("#b98d55")});
    visitRanks(line, 26, 0.08, h / line.length * 0.98, 0.5, [&](const Seat& s) {
      addLeaflet(b, s.at, (s.along + s.normal * 0.55).normalized(), s.normal,
                 0.012 + 0.026 * sin(PI * min(1.0, 0.12 + s.u * 0.8)), 0.0075, accent,
                 {.rows = 2, .droop = -0.2, .curve = -0.2 * s.side, .shape = attached});
    });
  }
  // Fertile fronds are taller, narrower and carry thin brown pinnae.
  const Colour spore("#5b3a22");
  for (int i = 0; i < 3; i++) {
    const double a = b.phase + 1.1 + i * 2.2;
    const Midrib line(polar(a, 0.02, 0.12), a, 0.93, [](double s) { return 1.45 - 0.35 * s; });
    addStalk(b, line, 0.004, 0.0012, rib);
    visitRanks(line, 30, 0.12, 0.99, 0.25, [&](const Seat& s) {
      addLeaflet(b, s.at, s.along, s.normal, 0.012, 0.009, accent, {.rows = 2, .shape = attached});
      addLeaflet(b, s.at, s.along, s.normal, 0.062 * pow(sin(PI * (0.1 + 0.84 * s.u)), 0.7), 0.0028, spore,
                 {.rows = 3, .tile = 0, .droop = 0.12, .curve = -0.25 * s.side, .light = 0.95});
    });
  }
}

// Kiokio. Long hanging fronds with a few big, wavy, sickle-shaped pinnae.
void kiokio(Brush& b) {
  const Colour &base = b.base, &accent = b.accent;
  const Colour rib = base.lerp(Colour("#b7ae62"), 0.55), blush("#c9584e"), thread("#4a3222");
  for (int i = 0; i < 26; i++) {
    const double a = i * golden;
    addLeaflet(b, polar(a, 0.03 * sqrt(i / 26.0)), polar(a, 0.5, 0.85), polar(a, -0.85, 0.5), 0.055, 0.008,
               b.varied(Colour("#5b4029"), 0.6), {.rows = 2, .tile = 0});
  }
  for (int i = 0; i < b.count; i++) {
    const double outer = 1 - (i + 0.5) / b.count, a = b.phase + i * golden;
    const double length = 1.28 * (0.8 + 0.25 * b.rng()) * (0.8 + 0.25 * outer);
    const double from = 1.32 - 0.3 * outer, to = -0.62 - 0.62 * outer + 0.25 * b.random();
    const Midrib line(polar(a, 0.03), a, length, [&](double s) { return from + (to - from) * pow(s, 1.12); },
                      {.sway = 0.12 * b.random()});
    const bool is_young = i >= b.count - 2;
    const Colour fresh = is_young ? base.lerp(accent, 0.5).lerp(blush, 0.2) : base.lerp(accent, 0.35 * b.rng());
    const Colour green = b.varied(fresh, 0.35);
    addStalk(b, line, 0.0062, 0.0014, rib, {.rows = 14});
    visitRanks(line, 17, 0.2, 0.99, [](double u) { return 0.1 + 0.75 * pow(u, 2.2); }, [&](const Seat& s) {
      const double size =
          0.235 * (0.42 + 0.95 * s.u) * sqrt(1 - pow(s.u, 2.6)) * (0.95 + 0.1 * b.rng()) + 0.02;
      addLeaflet(b, s.at, s.along, s.normal, size, 0.026 * (1 - 0.35 * s.u), green,
                 {.rows = 8, .droop = 0.24, .curve = -0.17 * s.side, .fold = 0.16,
                  .shape = [](double t, double) { return (1 - pow(t, 2.2)) * min(1.0, 0.72 + 3 * t) * 1.08; },
                  .wave = 0.2, .waves = 3.2,
                  .paint = [&](double t, double x, const Colour& c) {
                    return is_young ? c.lerp(blush, 0.5 * pow(t, 0.8)) : x == 0 ? c.lerp(rib, 0.45) : c;
                  }});
    });
    if (i % 7 != 2) continue;
    // Fertile fronds: nothing but dark threads along a green rib.
    const Midrib fertile(polar(a + 1, 0.03), a + 1.2, 0.95, [](double s) { return 1.4 - 0.9 * s * s; });
    addStalk(b, fertile, 0.005, 0.0015, rib);
    visitRanks(fertile, 24, 0.35, 0.99, 0.35, [&](const Seat& s) {
      addLeaflet(b, s.at, s.along, s.normal, 0.17 * sqrt(1 - pow(s.u, 2.2)) + 0.01, 0.0026, thread,
                 {.rows = 5, .tile = 0, .droop = 0.12, .curve = -0.3 * s.side, .light = 0.95});
    });
  }
}

// Hen and chickens. Lacy fronds that carry small bright green plantlets.
void hen(Brush& b) {
  constexpr double sag = 0.16;
  const Colour &base = b.base, &accent = b.accent, rib = base.lerp(Colour("#9fb35e"), 0.45), dark("#4c3a26");
  const auto cut = [](double t, double) { return std::array{0.3, 1.0, 0.62, 0.42}[size_t(rounded(t * 3))]; };
  const auto young = [](double t, double) { return std::array{0.2, 1.0, 0.55}[size_t(rounded(t * 2))]; };
  for (int i = 0; i < b.count; i++) {
    const double outer = 1 - (i + 0.5) / b.count, a = b.phase + i * golden;
    const double length = 0.92 * (0.82 + 0.22 * b.rng()) * (0.82 + 0.22 * outer);
    const double from = 1.42 - 0.36 * outer, to = 0.2 - 0.95 * outer + 0.2 * b.random();
    const Midrib line(polar(a, 0.022), a, length, [&](double s) { return from + (to - from) * pow(s, 1.15); },
                      {.sway = 0.08 * b.random()});
    const Colour fresh = base.lerp(accent, 0.25 * b.rng() + 0.2 * (1 - outer)), green = b.varied(fresh, 0.4);
    addStalk(b, line, 0.0052, 0.0011, rib, {.paint = [&](double t, double, const Colour& c, const V3&) {
      return dark.lerp(c, min(1.0, t * 5)) * (0.9 + 0.2 * t);
    }});
    visitRanks(line, 15, 0.26, 0.985, [](double u) { return 0.2 + 0.6 * pow(u, 1.6); }, [&](const Seat& s) {
      const auto& [u, side, k, foot, along, face] = s;
      const double reach = 0.17 * (1 - pow(u, 1.5)) * (0.9 + 0.18 * b.rng()) + 0.014;
      const V3 over = along.cross(face);
      const auto place = [&](double q) { return foot + along * (reach * q) + face * (-sag * reach * q * q); };
      addLeaflet(b, foot, along, face, reach, 0.0016 + 0.0016 * (1 - u), green.lerp(rib, 0.5),
                 {.rows = 3, .cols = 1, .droop = sag, .fold = 0});
      const int parts = int(max(3.0, rounded(8 * (1 - 0.7 * pow(u, 1.4)))));
      const auto addPart = [&](double q, int w) {
        const V3 d = (over * (w * 0.8) + along * (w ? 0.72 : 1)).normalized();
        const double size = (0.026 * (1 - 0.5 * q) + 0.006) * (0.55 + 0.5 * (1 - u));
        addLeaflet(b, place(q), d, face, size, size * 0.27, green,
                   {.rows = 3, .droop = 0.12, .shape = cut, .light = 0.9});
      };
      for (int j = 0; j < parts; j++)
        for (const int w : {-1, 1}) addPart(0.09 + 0.86 * (j + 0.22 * w) / parts, w);
      addPart(0.93, 0);
      // Bulbils sit on the upper face, each with a few tiny fronds.
      if (outer < 0.25 || (k * 7 + side + i * 5) % 6 > 0 || u > 0.93) return;
      const V3 seat = place(0.35 + 0.45 * b.rng());
      const Colour lime = b.varied(Colour("#a9cf4c"), 0.3);
      b.bead(seat, 0.0036, 0.0036, dark, {.rows = 2, .cols = 4});
      for (int m = 0; m < 3; m++) {
        const double g = b.phase * 7 + m * 2.2 + k, rise = 0.012 + 0.009 * b.rng();
        const V3 d = polar(g, 0.5, 0.85).normalized(), tip = seat + d * rise;
        addLeaflet(b, seat, d, polar(g, -0.85, 0.5), rise, 0.0011, lime,
                   {.rows = 1, .cols = 1, .droop = 0, .fold = 0});
        for (const double f : {-0.75, 0.0, 0.75})
          addLeaflet(b, tip, polar(g + f, 0.9, 0.4).normalized(), polar(g, -0.4, 0.9), 0.021, 0.0075, lime,
                     {.rows = 2, .droop = 0.25, .shape = young, .light = 0.95});
      }
    });
  }
}

// Shining spleenwort. A few large, glossy, tapering pinnae on a dark rib.
void shining(Brush& b) {
  const Colour &base = b.base, &accent = b.accent, rib("#3a2a1c"), scale("#5a4630");
  for (int i = 0; i < b.count; i++) {
    const double outer = 1 - (i + 0.5) / b.count, a = b.phase + i * golden;
    const double length = 0.98 * (0.75 + 0.3 * b.rng()) * (0.85 + 0.18 * outer);
    const double from = 1.4 - 0.36 * outer, to = 0.45 - 1.05 * outer + 0.22 * b.random();
    const Midrib line(polar(a, 0.025), a, length, [&](double s) { return from + (to - from) * pow(s, 1.2); },
                      {.sway = 0.1 * b.random()});
    const Colour fresh = base.lerp(accent, i > b.count - 4 ? 0.75 : 0.22 * b.rng()), green = b.varied(fresh, 0.35);
    addStalk(b, line, 0.0056, 0.0018, rib, {.paint = [&](double t, double, const Colour& c, const V3&) {
      return c.lerp(green, 0.55 * t * t);
    }});
    const auto addBlade = [&](const V3& at, const V3& d, const V3& n, double size, double half, int side) {
      addLeaflet(b, at, d, n, size, half, green,
                 {.rows = 9, .cols = 4, .droop = 0.2, .curve = -0.12 * side, .fold = 0.1,
                  // The base is cut away below and swells above. Teeth are fine and shallow.
                  .shape = [&](double t, double x) {
                    return (1 - pow(t, 2.1)) * min(1.0, (x * side < 0 ? 0.62 : 0.3) + 5.5 * t) *
                           (1.04 + (isOdd(t * 9) ? 0.045 : -0.02));
                  },
                  .paint = [&](double, double x, const Colour& c) {
                    return x == 0 ? c.lerp(accent, 0.3) : abs(x) < 0.6 ? c * 1.05 : c;
                  }});
    };
    visitRanks(line, 10, 0.27, 0.95, [](double u) { return 0.12 + 0.5 * u * u; }, [&](const Seat& s) {
      const V3 d = (s.along + s.normal * (0.12 * b.random())).normalized();
      addBlade(s.at, d, s.normal, 0.195 * (1 - 0.55 * pow(s.u, 1.8)) * (0.93 + 0.12 * b.rng()),
               0.028 * (1 - 0.32 * s.u * s.u), s.side);
    }, 0.25);
    addBlade(line.point(1), line.tangent(1), line.normal(1), 0.12, 0.021, 1);
  }
  const Colour young = accent.lerp(rib, 0.3);
  addKoru(b, polar(b.phase + 2, 0.02), b.phase + 2, 0.34, 0.03, 0.006, young,
          {.lean = 1.35, .turns = 1.6, .scales = 20, .scale = scale});
  addKoru(b, polar(b.phase + 4.4, 0.02), b.phase + 4.4, 0.22, 0.026, 0.0055, young,
          {.lean = 1.3, .turns = 1.8, .scales = 16, .scale = scale});
}

// Prince of Wales feathers. The segments of every pinna stand up out of the frond in several ranks, so that the whole
// blade becomes a deep, soft plume.
void plume(Brush& b) {
  constexpr double top = 0.14;
  const Colour &base = b.base, &accent = b.accent;
  addTrunk(b, 1.06 * top, 0.055, 0.01, 8, 0.18, Colour("#33241a"));
  for (int i = 0; i < b.count; i++) {
    const double outer = 1 - (i + 0.5) / b.count, a = b.phase + i * golden;
    const double length = 1.02 * (0.88 + 0.16 * b.rng()) * (0.8 + 0.22 * outer);
    const double from = 1.3 - 0.42 * outer, to = -0.35 - 1.0 * outer + 0.2 * b.random();
    const Midrib line(polar(a, 0.028, top), a, length, [&](double s) { return from + (to - from) * pow(s, 1.25); },
                      {.sway = 0.12 * b.random()});
    const Colour fresh = base.lerp(accent, 0.3 * b.rng() + 0.3 * (1 - outer)), green = b.varied(fresh, 0.35);
    const Colour low = green.lerp(green * 0.55, 0.55);
    addStalk(b, line, 0.0046, 0.001, Colour("#6d6a35").lerp(green, 0.35));
    // The frond is widest above the middle and narrows to tiny pinnae at the foot.
    visitRanks(line, 25, 0.06, 0.995, [](double u) { return 0.16 + 0.62 * pow(u, 1.6); }, [&](const Seat& s) {
      const auto& [u, side, k, at, d, n] = s;
      const double reach =
          0.168 * pow(sin(PI * pow(min(1.0, 0.03 + 0.97 * u), 0.86)), 0.85) * (0.86 + 0.28 * b.rng()) + 0.008;
      const V3 over = d.cross(n);
      const int m = int(max(3.0, rounded(14 * reach / 0.168)));
      addLeaflet(b, at, d, n, reach, 0.007, green * 0.6,
                 {.rows = 3, .cols = 1, .droop = 0.09, .fold = 0, .light = 0.8});
      for (int j = 0; j < m; j++)
        for (int w = 0; w < 4; w++) {
          const double q = (j + 0.5 + 0.3 * b.random()) / m;
          const bool is_tall = w > 1;
          const double lift = is_tall ? 0.7 + 0.5 * b.rng() : 0.1 + 0.25 * b.rng();
          const V3 along = (over * ((w % 2 ? 1 : -1) * (is_tall ? 0.5 : 1)) + d * 0.75 + n * lift).normalized();
          // Turn the broad side of an upright segment along the pinna.
          const V3 broad = n - d * 0.4, face = (broad + along * -broad.dot(along)).normalized();
          addLeaflet(b, at + d * (reach * q) + n * (-0.09 * reach * q * q), along, face,
                     (0.019 + 0.012 * b.rng()) * (0.45 + 0.55 * min(1.0, reach / 0.09)) * (1.25 - 0.5 * q), 0.0047,
                     is_tall ? green : low,
                     {.rows = 1, .cols = 1, .fold = 0, .shape = [](double t, double) { return t > 0 ? 0.3 : 1; },
                      .light = 0.72});
        }
    });
  }
  for (int i = 0; i < 2; i++)
    addKoru(b, polar(b.phase + 1.7 * i, 0.015, top), b.phase + 1.7 * i, 0.16 + 0.1 * i, 0.024, 0.006,
            Colour("#8a7440"), {.lean = 1.4, .turns = 1.9, .scales = 26, .scale = Colour("#a98a55")});
}

// Kidney fern. A carpet of round, folded, almost transparent fronds on wiry stalks.
void kidney(Brush& b) {
  const Colour &base = b.base, &accent = b.accent, wire("#2f2418"), root("#8a7a58");
  std::vector<V3> feet;
  // Fronds rise one by one from creeping stems. The patch frays out along an uneven edge.
  for (int n = 0; n < b.count * 14 && int(feet.size()) < b.count; n++) {
    const double a = tau * b.rng(), q = pow(b.rng(), 0.62);
    const double edge = 0.29 * (1 + 0.2 * sin(2 * a + b.phase) + 0.16 * sin(5 * a - 2 * b.phase));
    const V3 foot = polar(a, q * edge);
    const auto near = std::ranges::min_element(feet, {}, [&](const V3& other) { return other.distanceTo(foot); });
    if (near != feet.end()) {
      const V3 start = *near;
      const double gap = start.distanceTo(foot);
      if (gap < 0.031 * (1 + 0.75 * q * q)) continue;
      const V3 middle = (start + foot) * 0.5 + polar(a + 1.5, 0.12 * gap * b.random());
      b.sweep([&](double t) {
        V3 place = start.lerp(middle, t).lerp(middle.lerp(foot, t), t);
        place.y = 0.0006;
        return place;
      }, 0.0008, root, {.rows = 4, .cols = 3});
    }
    feet.push_back(foot);
    const double face = a + PI + 0.75 * b.random(), h = 0.036 + 0.044 * b.rng() * (1 - 0.4 * q);
    const Midrib line(foot, face + PI, h, [](double s) { return 1.45 - 0.2 * s; });
    b.sweep([&](double t) { return line.point(t); }, 0.0011, wire, {.rows = 3, .cols = 4});
    const V3 seat = line.point(1);
    const double size = 0.0345 * (0.72 + 0.42 * b.rng());
    const bool is_old = b.rng() < 0.1;
    const Colour fresh = is_old ? base.lerp(Colour("#6b5a2c"), 0.4) : base.lerp(accent, 0.5 * b.rng());
    const Colour tone = b.varied(fresh, 0.25), bright = tone.lerp(accent, 0.75);
    // The blade stands on its stalk and looks up and outwards. Two round lobes meet behind the notch.
    const double tilt = 0.8 + 0.5 * b.rng();
    const V3 along = polar(face, cos(tilt), sin(tilt)), normal = polar(face, -sin(tilt), cos(tilt));
    const V3 side = polar(face + PI / 2);
    const double cup = 0.3 + 0.45 * b.rng(), wave = 0.035 + 0.05 * b.rng(), spin = tau * b.rng();
    const auto rim = [&](double f, double t) {
      const double reach = size * t * (1 + 0.16 * square(sin(f)) - 0.42 * square(max(0.0, abs(f) - 1.9)));
      const double z = size * t * t * (cup * (0.6 + 0.4 * square(sin(f))) + wave * sin(4 * f + spin));
      return seat + along * (reach * cos(f)) + side * (reach * sin(f)) + normal * z;
    };
    // Thin tissue glows towards the margin. Pale veins fan out from the stalk.
    b.patch(5, 24, 2, [&](double u, double t, int, int k) -> Brush::Dot {
      return {rim((2 * u - 1) * 2.52, t > 0 ? t : 0.02),
              tone.lerp(bright, t * t) * ((k % 2 ? 1.05 : 0.95) * (0.66 + 0.36 * t))};
    });
    if (is_old || b.rng() > 0.5) continue;
    // Dark spore cups stand side by side along the margin.
    for (int k = 0; k < 25; k++) {
      const double f = (k / 24.0 - 0.5) * 4.7;
      const V3 from = rim(f, 0.985);
      addLeaflet(b, from, (rim(f, 1.1) - from).normalized(), normal, 0.0038, 0.0017,
                 Colour(k % 3 ? "#38401c" : "#54491f"),
                 {.rows = 1, .cols = 1, .tile = 0, .droop = 0, .fold = 0,
                  .shape = [](double t, double) { return 0.75 + 0.35 * t; }, .light = 0.9});
    }
  }
}

// King fern. A few huge, glossy fronds, twice divided into long blunt pinnules.
void king(Brush& b) {
  constexpr double sag = 0.24;
  const Colour &base = b.base, &accent = b.accent, flesh("#3c4a26"), bark("#2c2018");
  // The swollen stock keeps the ear-shaped feet of old fronds.
  b.bead({0, 0.12, 0}, 0.17, 0.13, bark,
         {.rows = 8, .cols = 14, .tile = 0,
          .shape = [](double z, double a) { return 1 + 0.12 * cos(5 * a + 3 * z); }});
  for (int i = 0; i < 12; i++)
    b.bead(polar(i * golden, 0.13, 0.05 + 0.012 * i), 0.045, 0.06, b.varied(bark, 0.7),
           {.rows = 4, .cols = 6, .tile = 0});
  for (int i = 0; i < b.count; i++) {
    const double outer = 1 - (i + 0.5) / b.count, a = b.phase + i * golden;
    const double length = 2.6 * (0.86 + 0.16 * b.rng()) * (0.86 + 0.16 * outer);
    const double from = 1.48 - 0.2 * outer, to = 0.1 - 0.75 * outer + 0.12 * b.random();
    const Midrib line(polar(a, 0.08, 0.12), a, length, [&](double s) { return from + (to - from) * pow(s, 1.9); },
                      {.sway = 0.05 * b.random()});
    const Colour fresh = base.lerp(accent, 0.3 * b.rng()), green = b.varied(fresh, 0.3);
    const Colour rib = green.lerp(Colour("#8a9a55"), 0.4);
    addStalk(b, line, 0.024, 0.005, flesh,
             {.rows = 18, .cols = 8, .paint = [&](double t, double, const Colour& c, const V3&) {
               return bark.lerp(c, min(1.0, 6 * t)).lerp(rib, max(0.0, t * 1.3 - 0.4)) * 0.95;
             }});
    const auto addFeather = [&](const V3& foot, const V3& along, const V3& face, double reach) {
      const V3 over = along.cross(face);
      const int pairs = int(max(6.0, rounded(reach / 0.066)));
      const auto place = [&](double q) { return foot + along * (reach * q) + face * (-sag * reach * q * q); };
      b.sweep(place, [](double t) { return 0.0062 - 0.0045 * t; }, rib, {.rows = 5, .cols = 4});
      const auto addPinnule = [&](double q, int w) {
        const V3 d = (over * w + along * (w ? 0.42 + 0.3 * q : 1) + face * (-0.5 * q * sag)).normalized();
        addLeaflet(b, place(q), d, face, (0.172 - 0.055 * q * q) * (0.94 + 0.1 * b.rng()), 0.0195, green,
                   {.rows = 5, .droop = 0.17, .curve = -0.05 * w, .fold = 0.16,
                    .shape = [](double t, double) { return pow(1 - pow(t, 5), 0.7) * min(1.0, 0.62 + 4 * t); },
                    .wave = 0.13, .waves = 1.5,
                    .paint = [&](double, double x, const Colour& c) { return x == 0 ? c.lerp(rib, 0.35) : c; }});
      };
      for (int j = 0; j < pairs; j++)
        for (const int w : {-1, 1}) addPinnule(0.07 + 0.92 * (j + 0.5 + 0.15 * w) / pairs, w);
      addPinnule(0.99, 0);
    };
    visitRanks(line, 8, 0.36, 0.95, [](double u) { return 0.22 + 0.5 * u * u; }, [&](const Seat& s) {
      const double reach = 0.72 * (1 - 0.6 * pow(s.u, 1.7)) * (0.94 + 0.1 * b.rng());
      const V3 along = (s.along + s.normal * (0.1 * b.random())).normalized();
      addFeather(s.at, along, (s.normal + along * -s.normal.dot(along)).normalized(), reach);
    }, 0.12);
    addFeather(line.point(1), line.tangent(1), line.normal(1), 0.4);
  }
  addKoru(b, polar(b.phase + 2.2, 0.05, 0.12), b.phase + 2.2, 0.95, 0.085, 0.02, flesh.lerp(accent, 0.25),
          {.lean = 1.45, .turns = 2, .scales = 40, .scale = Colour("#4d3a22")});
}

// Button fern. Low, spreading fronds with two neat rows of round leaflets.
void button(Brush& b) {
  const Colour &base = b.base, &accent = b.accent, young = accent.lerp(Colour("#8fb04c"), 0.45);
  for (int i = 0; i < b.count; i++) {
    const double outer = 1 - (i + 0.5) / b.count, a = b.phase + i * golden;
    const double length = 0.36 * (0.75 + 0.35 * b.rng()) * (0.75 + 0.3 * outer);
    const double from = 1.25 - 0.62 * outer, to = 0.05 - 0.6 * outer + 0.3 * b.random();
    const Midrib line(polar(a, 0.018), a, length,
                      [&](double s) { return from + (to - from) * pow(min(1.0, s * 1.25), 0.8); },
                      {.sway = 0.22 * b.random(), .ground = 0.012});
    const Colour fresh = base.lerp(accent, 0.25 * b.rng()), old = b.varied(fresh, 0.35);
    addStalk(b, line, 0.0016, 0.0008, Colour("#5b3320"));
    // The rib is rough with short rusty hairs.
    for (int k = 0; k < 16; k++)
      addLeaflet(b, line.point(0.04 + 0.056 * k), polar(k * golden, 0.8, 0.5), polar(k * golden, -0.5, 0.8), 0.0048,
                 0.0005, Colour("#93603a"), {.rows = 1, .cols = 1, .tile = 0});
    const bool is_fresh = i > b.count - 5;
    visitRanks(line, int(rounded(20 * length / 0.36)), 0.16, 0.985,
               [](double u) { return 0.12 + 0.35 * pow(u, 3); }, [&](const Seat& s) {
      const double size = 0.0198 * (1 - 0.45 * pow(s.u, 3)) * (0.92 + 0.14 * b.rng());
      const V3 d = (s.along + s.normal * (0.12 + 0.22 * b.random())).normalized();
      addLeaflet(b, s.at + d * 0.0014, d, s.normal, size, size * 0.41,
                 b.varied(is_fresh ? young : old.lerp(young, 0.35 * s.u * s.u), 0.25),
                 {.rows = 6, .cols = 4, .droop = 0.12, .fold = -0.12,
                  .shape = [](double t, double) {
                    return sqrt(max(0.0, 1 - square(2 * t - 1))) * 1.02 + 0.03;
                  },
                  .light = 0.9,
                  .paint = [](double, double x, const Colour& c) { return c * (1 + 0.06 * (1 - abs(x))); }});
    }, 0.24);
  }
}

// Umbrella fern. Each thin stalk ends in forking arms that spread and hang like a parasol. Older stalks grow on and
// open a second one above.
void umbrella(Brush& b) {
  constexpr double start = 0.03;  // of the leaflets on an arm
  const Colour &base = b.base, &accent = b.accent, rib = base.lerp(Colour("#a58a45"), 0.5), scale("#8a5f35");
  const auto addArm = [&](const V3& at, double a, double length, double from, double to, const Colour& green) {
    const Midrib line(at, a, length, [&](double s) { return from + (to - from) * s; }, {.sway = 0.05 * b.random()});
    addStalk(b, line, 0.0017, 0.0007, rib, {.rows = 6, .cols = 4});
    visitRanks(line, int(rounded(33 * (1 - start) * length / 0.36)), start, 0.995,
               [](double u) { return 0.32 + 0.4 * pow(u, 3); }, [&](const Seat& s) {
      addLeaflet(b, s.at, s.along, s.normal,
                 0.0285 * min(1.0, 0.55 + 2.6 * s.u) * pow(1 - pow(s.u, 4.5), 0.8) + 0.002, 0.0043, green,
                 {.rows = 2, .cols = 1, .droop = 0.06, .curve = -0.06 * s.side, .fold = 0,
                  .shape = [](double t, double) { return 1 - 0.55 * t; }, .light = 0.9});
    }, 0.1);
  };
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + i * golden;
    const int tiers = i < b.count * 0.45 ? 2 : 1;
    const double h = (tiers == 2 ? 0.37 : 0.28) + 0.16 * b.rng();
    V3 low = polar(a, i ? 0.44 * sqrt((i + 0.2) / b.count) : 0);
    for (int tier = 0; tier < tiers; tier++) {
      const double direction = a + 0.6 * b.random();
      const V3 lean = polar(direction, 0.05 + 0.03 * b.rng());
      const double rise = tier ? 0.2 + 0.05 * b.rng() : h;
      const V3 high{low.x + lean.x, low.y + rise, low.z + lean.z};
      b.sweep([&](double t) { return low.lerp(high, t) + lean * (0.5 * t * (1 - t)); },
              [&](double t) { return (0.0034 - 0.0008 * t) * (tier ? 0.75 : 1); }, rib, {.rows = 5, .cols = 5});
      const Colour fresh = base.lerp(accent, tier || tiers == 1 ? 0.4 + 0.4 * b.rng() : 0.15 * b.rng());
      const Colour green = b.varied(fresh, 0.35);
      // Two main arms fork twice, always turning a little further around.
      const double spin = a + 1.1 * b.random(), size = 0.33 * (0.85 + 0.22 * b.rng()) * (tier ? 0.82 : 1);
      for (const int s : {-1, 1})
        for (const int f : {-1, 1}) {
          const double q = spin + s * (PI / 2) + f * 0.62;
          const Midrib line(high, q, 0.035 * size / 0.33, [](double) { return 0.35; });
          addStalk(b, line, 0.002, 0.0016, rib, {.rows = 2, .cols = 4});
          for (const int g : {-1, 0, 1}) {
            const double turn = q + g * 0.52 + 0.08 * b.random();
            const double length = size * (1 - 0.1 * abs(g)) * (0.93 + 0.12 * b.rng());
            addArm(line.point(1), turn, length, 0.42 - 0.06 * abs(g), -0.95 + 0.16 * b.random(), green);
          }
        }
      // A scaly bud rests in the centre of the parasol.
      b.bead(high, 0.0045, 0.008, scale, {.rows = 3, .cols = 5});
      low = high;
    }
  }
}

// A leaf of clematis: three leaflets that turn their upper faces to the light.
void addTrefoil(Brush& b, const V3& at, const V3& d, double size, const Colour& green, const Colour& wood) {
  const V3 light = (d * -d.y + upward + polar(tau * b.rng()) * 0.35).normalized(), hand = at + d * (size * 0.55);
  const V3 over = d.cross(light).normalized(), face = over.cross(d).normalized();
  b.stem(at, hand, 0.0013, 0.001, green.lerp(wood, 0.3), {.cols = 3});
  for (const int s : {-1, 0, 1}) {
    const V3 along = (d * (s ? 0.2 : 1) + over * s).normalized();
    addLeaflet(b, hand + along * (size * (s ? 0.06 : 0.12)), along, face, size * (s ? 1.02 : 1.2), size * 0.33, green,
               {.rows = 3, .droop = 0.2, .fold = 0.12,
                .shape = [](double t, double) {
                  return sqrt(clamp(0.02 + 2.6 * t)) * (1 - pow(t, 2.4)) * 1.08;
                },
                .paint = [&](double, double x, const Colour& c) { return x == 0 ? c.lerp(b.accent, 0.24) : c; }});
  }
}

void addClematisFlower(Brush& b, const V3& at, const V3& axis, double r) {
  const Colour white("#f9fcff"), shaded("#eaf3e6");
  V3 side = polar(tau * b.rng());
  side = (side + axis * -side.dot(axis)).normalized();
  const V3 over = axis.cross(side);
  const int petals = b.rng() < 0.2 ? 7 : 6;
  const double open = 0.12 + 0.35 * b.rng();
  for (int k = 0; k < petals; k++) {
    const double q = k * tau / petals + 0.08 * b.random();
    const V3 d = (side * cos(q) + over * sin(q) + axis * open).normalized();
    const V3 n = (axis + d * -axis.dot(d)).normalized();
    const double length = r * (0.94 + 0.1 * b.rng());
    addLeaflet(b, at + d * (0.04 * r), d, n, length, r * 0.235, white,
               {.rows = 3, .tile = 2, .droop = 0.16 * b.random() + 0.08, .fold = 0.22,
                .shape = [](double t, double) { return min(1.0, 0.3 + 2 * t) * pow(1 - pow(t, 4.5), 0.7); },
                .paint = [&](double t, double x, const Colour&) {
                  return (white * (1.03 - 0.03 * abs(x))).lerp(shaded, t < 0.3 ? 0.6 : 0);
                }});
  }
  b.bead(at + axis * (r * 0.07), r * 0.14, r * 0.11, Colour("#dcc93a"), {.axis = axis, .rows = 3, .cols = 6});
  for (int k = 0; k < 9; k++) {
    const double q = k * golden, reach = 0.12 + 0.32 * sqrt(k / 9.0);
    const V3 out = side * (cos(q) * reach) + over * (sin(q) * reach) + axis * (0.36 - 0.35 * reach);
    const V3 d = out.normalized();
    V3 face = axis + d * -axis.dot(d);
    if (face.lengthSq() < 0.01) face = side;
    addLeaflet(b, at, d, face.normalized(), r * out.length(), r * 0.034, Colour("#f2c81c"),
               {.rows = 2, .cols = 1, .tile = 2, .droop = 0, .fold = 0,
                .shape = [](double t, double) { return t < 0.9 ? 0.55 : 1.4; }, .light = 0.95});
  }
}

// Puawānanga. Twisted old stems climb to a hanging tangle of leathery leaves in threes, covered with white six-pointed
// stars.
void clematis(Brush& b) {
  const Colour &base = b.base, &accent = b.accent, wood("#75604a");
  const auto climb = [&](int k, double t) {
    const double q = 6 * t + 2.1 * k, lean = b.phase + 2.1 * k;
    return V3{0.055 * sin(q) + 0.16 * t * t * cos(lean), 1.85 * t, 0.055 * cos(q) + 0.16 * t * t * sin(lean)};
  };
  for (int k = 0; k < 3; k++)
    b.sweep([&](double t) { return climb(k, t); }, [&](double t) { return 0.02 - 0.008 * t - 0.003 * k; }, wood,
            {.rows = 26, .cols = 7, .sculpt = [](const V3& place, const V3& centre, double t, double q) {
              return centre.lerp(place, 1 + 0.2 * cos(3 * q + 22 * t));
            }});
  for (int i = 0; i < b.count; i++) {
    // Most shoots spill from the top and hang to the ground. Some scramble low.
    const bool is_low = i % 5 == 4;
    const double t0 = is_low ? 0.05 + 0.3 * b.rng() : 0.45 + 0.55 * pow(std::fmod(i * 0.7549, 1), 0.6);
    const double a = b.phase + i * golden;
    const double length = is_low ? 0.6 + 0.3 * b.rng() : 0.55 + 0.5 * b.rng() + 0.85 * t0;
    const double from = (is_low ? 0.7 : 0.25) + 0.7 * b.rng(), to = is_low ? -0.9 : -1.5 + 0.12 * b.random();
    const Midrib line(climb(i % 3, t0), a, length, [&](double s) {
      return from + (to - from) * pow(min(1.0, (is_low ? 1.12 : 2.1) * s), 0.8);
    }, {.sway = 0.2 * b.random()});
    addStalk(b, line, 0.0045, 0.0012, wood.lerp(base, 0.3), {.rows = 10, .cols = 4});
    const int nodes = int(rounded(3 + 5.2 * length));
    for (int j = 0; j < nodes; j++) {
      const double s = 0.1 + 0.9 * (j + 0.5 * b.rng()) / nodes, q = j % 2 ? 0.35 : 1.25;
      const V3 node = line.point(s), along = line.tangent(s);
      for (const int side : {-1, 1}) {
        const V3 d = (line.side * (side * cos(q)) + line.normal(s) * (sin(q) * (side > 0 ? 1 : 0.35)) + along * 0.35)
                         .normalized();
        const double size = 0.09 * (0.8 + 0.4 * b.rng());
        const Colour fresh = base.lerp(accent, 0.25 * b.rng());
        addTrefoil(b, node, d, size, b.varied(fresh, 0.4), wood);
      }
      // Flowers open in loose groups above the leaves on the outer half.
      if (s < 0.3 || (j + i) % 2) continue;
      const int group = 1 + int(rounded(1.9 * b.rng()));
      for (int k = 0; k < group; k++) {
        const V3 out = polar(a + (k - 1) * 0.8 + 0.35 * b.random(), 0.75, 0.75).normalized();
        const V3 face = out + along * (0.25 * b.random());
        const V3 reach = polar(a + (k - 1) * 1.15 + 0.4 * b.random(), 0.62, 0.72);
        const V3 tip = node + reach * (0.12 + 0.05 * b.rng());
        b.stem(node, tip, 0.0013, 0.0011, base.lerp(Colour("#a6b06a"), 0.5), {.cols = 3});
        addClematisFlower(b, tip, face.normalized(), 0.066 * (0.84 + 0.3 * b.rng()));
      }
    }
  }
}

// A heavy tuft of long, narrow, arching leaves above a collar of dead ones.
void addKiekieTuft(Brush& b, const V3& at, const V3& axis, double length, bool is_flowering) {
  constexpr int count = 46;
  const Colour dead("#9a7c50"), cream("#fbffee");
  // The heart of a flowering tuft stays open around its bracts.
  for (int i = 0; i < count * (is_flowering ? 0.62 : 1); i++) {
    const double u = (i + 0.5) / count, a = b.phase + i * golden;
    const double reach = length * (0.82 + 0.3 * b.rng()) * (1 - 0.35 * pow(u, 4));
    const bool is_old = i < count * 0.1;
    const double from = is_old ? -0.25 : 0.3 + 1.17 * pow(u, 0.8);
    const double to = is_old ? -1.52 : from - 1.7 + 0.5 * u + 0.25 * b.random();
    const Midrib line(at + axis * (0.15 * u - 0.05) + polar(a, 0.012), a, reach,
                      [&](double s) { return from + (to - from) * pow(s, 1.3); },
                      {.sway = 0.12 * b.random(), .steps = 14});
    const Colour fresh = is_old ? dead : b.base.lerp(b.accent, 0.55 * b.rng());
    const Colour tint = b.varied(fresh, is_old ? 0.7 : 0.45);
    const double half = 0.0235 * (is_old ? 0.75 : 1);
    b.patch(8, 2, 1, [&](double w, double t) -> Brush::Dot {
      const double x = 2 * w - 1, e = half * (min(1.0, 0.7 + 3 * t) * (1 - pow(t, 3)) + 0.02);
      const Colour c = tint * (0.72 + 0.42 * sqrt(t) + (x != 0 ? 0 : -0.08));
      return {line.point(t) + line.side * (x * e) + line.normal(t) * (0.42 * abs(x) * e),
              t == 0 && !is_old ? c.lerp(cream, 0.35) : c};
    });
  }
  if (!is_flowering) return;
  // Fleshy cream bracts open around three upright spikes.
  const V3 top = at + axis * 0.19;
  b.stem(at, top, 0.017, 0.02, b.base.lerp(cream, 0.5), {.cols = 6});
  for (int i = 0; i < 9; i++) {
    const double a = i * golden, tilt = 0.45 + 0.6 * (1 - i / 9.0);
    addLeaflet(b, top + polar(a) * 0.012, polar(a, tilt, 0.8).normalized(), polar(a, -0.8, tilt).normalized(),
               0.27 * (1.1 - 0.35 * i / 9), 0.043, cream,
               {.rows = 5, .tile = 2, .droop = 0.12, .fold = 0.35,
                .shape = [](double t, double) { return min(1.0, 0.6 + 2 * t) * (1 - pow(t, 2.4)); }, .light = 1});
  }
  for (int i = 0; i < 3; i++) {
    const V3 d = polar(i * 2.1, 0.25, 1).normalized(), foot = top + polar(i * 2.1) * 0.012;
    b.sweep([&](double t) { return foot + d * (0.13 * t); },
            [](double t) { return 0.012 * sqrt(1.02 - pow(t, 6)); }, cream.lerp(Colour("#cdbd72"), 0.5),
            {.rows = 6, .cols = 7, .tile = 3});
  }
}

// Kiekie. Ringed climbing stems end in tufts.
void kiekie(Brush& b) {
  const Colour wood("#8b7254"), bast = wood.lerp(Colour("#9a7c50"), 0.4);
  for (int i = 0; i < b.count; i++) {
    // Stems creep in from their own roots, climb past each other and lean out at unequal heights.
    const double a = b.phase + i * golden;
    const bool is_low = i == b.count - 1;
    const double h = is_low ? 0.42 : 2.2 - 1.35 * pow(double(i) / (b.count - 1), 0.85) + 0.12 * b.random();
    const double foot = 0.2 + 0.3 * b.rng(), out = is_low ? 0.62 : 0.16 + 0.5 * (double(i) / b.count) + 0.12 * b.rng();
    const double lean = a + 2.4 + 0.5 * b.random();
    const auto path = [&](double t) {
      const double q = pow(1 - t, 2.4), e = pow(t, 2.2), w = 5.2 * t * h + a;
      return polar(a, foot * q) + polar(lean, out * e) + polar(w, 0.06 * sin(PI * t)) +
             V3{0.1 * t, 0.012 + h * pow(t, 1.3), 0};
    };
    const int rows = int(rounded(14 + 22 * h));
    // Raised rings mark the fallen leaves.
    b.sweep(path, [](double t) { return 0.021 - 0.004 * t; }, wood,
            {.rows = rows, .cols = 8,
             .sculpt = [&](const V3& place, const V3& centre, double t, double) {
               return centre.lerp(place, isOdd(t * rows) ? 1.13 : 0.93);
             },
             .paint = [&](double t, double, const Colour& c, const V3&) {
               return c * (isOdd(t * rows) ? 1.08 : 0.72);
             }});
    // Short clinging roots reach sideways in combs. A few long ones hang free.
    for (int k = 0; k < 15 * h; k++) {
      const V3 at = path(0.08 + 0.8 * b.rng());
      const double q = a + 1.1 * b.random() + (k % 2 ? 0 : PI);
      const bool is_long = k % 5 == 0;
      const double drop = min(at.y, is_long ? 0.25 + 0.4 * b.rng() : 0.07 + 0.12 * b.rng());
      addLeaflet(b, at, polar(q, is_long ? 0.22 : 1, is_long ? -1 : -0.25).normalized(),
                 polar(q, is_long ? 1 : 0.3, is_long ? 0.2 : 1).normalized(), drop, is_long ? 0.0042 : 0.004,
                 b.varied(bast, 0.4),
                 {.cols = 1, .tile = 0, .droop = 0.35, .fold = 0,
                  .shape = [](double t, double) { return 1 - 0.7 * t; }});
    }
    const V3 at = path(1), axis = ((at - path(0.95)).normalized() + upward * 0.75).normalized();
    addKiekieTuft(b, at, axis, (is_low ? 0.62 : 0.78) * (0.88 + 0.2 * b.rng()), i < 3);
  }
}

constexpr std::pair<std::string_view, Form> forms[] = {
    {"nzCrown", crown},       {"nzKiokio", kiokio},     {"nzHen", hen},       {"nzShining", shining},
    {"nzPlume", plume},       {"nzKidney", kidney},     {"nzKing", king},     {"nzButton", button},
    {"nzUmbrella", umbrella}, {"nzClematis", clematis}, {"nzKiekie", kiekie},
};

}  // namespace

Form newZealandFernForm(const Row& nature) {
  for (const auto& [name, form] : forms)
    if (nature.is("form", name)) return form;
  return nullptr;
}

}  // namespace treegen
