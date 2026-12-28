// What lies and grows on the ground of a wood: fungi, logs, stumps, and litter. Ported from nature/forest-floor.js.
#include "nature/forms.hpp"
#include "nature/mast.hpp"
#include "nature/reliefs.hpp"
#include "nature/turned.hpp"

namespace treegen {

using std::abs, std::cos, std::max, std::min, std::pow, std::sin, std::sqrt;

namespace {

// --- Fungi ------------------------------------------------------------------

// A pear: the round head runs into the sterile stalk without a joint.
void addPuffball(Brush& b, const V3& foot, double h, double r) {
  const Colour tint = b.varied(b.base.lerp(b.accent, 0.3));
  b.bead(foot + upward * (h * 0.5), r * 0.98, h * 0.5, tint,
         {.rows = b.close ? 34 : 22, .cols = b.close ? 44 : 28,
          .shape = [](double z, double a) {
            const double stalk = clamp((0.25 - z) / 0.75);
            return (1 - 0.1 * z * z) * (1 - 0.42 * pow(stalk, 0.8)) * (1 + 0.45 * pow(stalk, 5)) *
                   (1 + 0.02 * sin(3 * a + 5 * z));
          },
          .paint = [&](double t, double, const Colour& c, const V3&) {
            return c.lerp(b.base, 1 - t) * (0.76 + 0.3 * t);
          }});
}

// Stem and cap are one trumpet, with ridges that run down it and a wavy margin.
void addChanterelle(Brush& b, int i, const V3& foot, double a, double h, double r, const Colour& tint) {
  const double lean = 0.13 * h;
  addVessel(b, foot, [=](double k, double d) -> Turning {
    const double fold = 0.62 * sin(3 * d + i) + 0.38 * sin(7 * d - 2 * i);
    const double flare = r * (0.2 + 0.1 * pow(1 - k, 3) + 0.8 * pow(k, 3.4));
    return {min(1.0, k / 0.09) * flare * (1 + 0.09 * fold * pow(k, 5)),
            h * (0.98 * pow(max(0.0, (k - 0.09) / 0.91), 0.92) - 0.17 * pow(k, 9) + 0.07 * fold * pow(k, 7))};
  }, h * 0.05,
            {.rows = b.close ? 46 : 30, .cols = b.close ? 72 : 40, .tile = 2, .inner_tile = 3,
             .warp = [&](V3& place, double k, double, double) { place += polar(a) * (lean * k * k); },
             .paint = [&](double k, double, bool is_inner) {
               return is_inner ? tint.lerp(b.accent, 0.5) * (0.8 + 0.3 * k)
                               : b.base.lerp(tint, 0.25 + 0.3 * k) * (0.8 + 0.26 * k);
             }});
}

// A tall bullet that opens a little at the inky margin with age.
void addInkCap(Brush& b, int i, const V3& at, double h, double r) {
  const Colour crown = b.accent.lerp(Colour("#8a5c34"), 0.75), ink("#2c2629"), white = b.base.lerp(Colour(), 0.55);
  const bool is_old = i % 3 == 1;
  const double top = 0.565 * h, bottom = -0.13 * h;
  const auto place = [&](double t, double a) {
    const double radius = r * (0.62 + 0.36 * pow(t, 0.7)) * sqrt(max(0.0, 1 - pow(1 - t, 3.1))) *
                          (is_old ? 1 + 0.3 * pow(t, 7) : 1 - 0.13 * pow(t, 8));
    return at + polar(a) * (radius * (1 + 0.02 * sin(5 * a))) +
           upward * (top + (bottom - top) * (1 - pow(1 - t, 1.25)));
  };
  const auto colourAt = [&](double t) {
    return crown.lerp(white, clamp((t - 0.06) * 9))
        .lerp(ink, clamp((t - (is_old ? 0.72 : 0.93)) * (is_old ? 5 : 9)) * 0.85);
  };
  const int cols = b.close ? 34 : 22;
  b.patch(b.close ? 22 : 14, cols, 3, [&](double u, double s) -> Brush::Dot {
    const double t = pow(s, 1.7);
    return {place(t, u * tau), colourAt(t) * (0.94 + 0.1 * (1 - t))};
  }, true);
  const V3 middle = at + upward * (bottom * 0.3);
  b.patch(4, cols, 2, [&](double u, double t) -> Brush::Dot {
    return {place(1, u * tau).lerp(middle, t), ink * (1.5 - 0.6 * t)};
  }, true);
  // Upturned scales in loose rows, browner toward the crown.
  const int n = b.close ? 120 : 64;
  for (int k = 0; k < n; k++) {
    const double t = 0.1 + 0.82 * pow((k + b.rng()) / n, 0.85), a = k * golden + 0.4 * b.random();
    const double size = r * (0.36 + 0.2 * b.rng()), rise = size * (0.16 + 0.24 * b.rng());
    b.blade(place(t, a), polar(a, 0.25, -1).normalized(), size, rise, size * 0.27,
            colourAt(t).lerp(crown, clamp(0.75 - t) * 0.6),
            {.rows = 3, .cols = 2, .tile = 3, .arch = -size * 0.03, .power = 0.45,
             .paint = [&](double y, double, const Colour& c) { return c.lerp(crown, 0.4 * y) * 1.1; },
             .axis = polar(a)});
  }
}

void addMorelCap(Brush& b, const V3& at, double h, double r, const Colour& colour) {
  constexpr double length = 0.3;
  const MorelPits pits(b.p.seed);
  const double spin = b.rng();
  const Colour tint = b.base.lerp(colour, 0.72);
  b.bead(at + upward * (h * length * 0.82), r * 0.92, h * length, colour,
         {.rows = b.close ? 44 : 30, .cols = b.close ? 64 : 36, .angle = spin * tau,
          .shape = [&](double z, double x) {
            return (1 - 0.2 * z) * (1 - 0.3 * pits(x / tau, std::asin(clamp((z + 1) / 2) * 2 - 1) / PI + 0.5));
          },
          .paint = [&](double t, double x, const Colour&, const V3&) {
            return tint * (0.72 + 0.85 * square(1 - pits(x / tau, t)) + 0.12 * t);
          }});
}

// Both sides of a wide cap. Fly agarics have warts on theirs.
void addWideCap(Brush& b, int i, const V3& at, double h, double r, const Colour& colour) {
  const bool is_bolete = b.form == "bolete";
  const auto cap = [&](double t, double a, bool is_below) {
    const double flute = 0.68 * sin(a * 6 + i) + 0.32 * cos(a * 13 - 2 * t);
    const double radius = r * (0.003 + 0.997 * t) * (1 + 0.022 * flute);
    const double y = is_below ? -0.043 * (1 - t) + 0.024 * sin(a * 52) * (1 - t)
                              : (is_bolete ? 0.38 : 0.31) * sqrt(max(0.0, 1 - t * t));
    return at + polar(a) * radius + upward * (h * (y + (0.01 + 0.008 * t) * flute * t));
  };
  for (const bool is_below : {false, true})
    b.patch(b.close ? 19 : 12, b.close ? 64 : 36, is_below && !is_bolete ? 2 : 3,
            [&](double u, double t) -> Brush::Dot {
              const double a = u * tau;
              const double light =
                  is_below ? 0.61 + 0.26 * t + 0.085 * cos(a * 37) : 1.14 - 0.27 * t + 0.06 * sin(a * 6);
              return {cap(t, a, is_below), (is_below ? b.base : colour.lerp(b.base, pow(t, 23) * 0.5)) * light};
            }, true);
  if (b.form != "agaric") return;
  for (int k = 0; k < 43; k++)
    b.bead(cap(sqrt((k + 0.28) / 44) * 0.96, golden * k, false), r * (0.038 + 0.039 * b.rng()), h * 0.022, b.base,
           {.rows = 3, .cols = 6});
}

void fungi(Brush& b) {
  const std::string_view f = b.form;
  const bool is_morel = f == "morel", is_ink = f == "ink";
  const double shaft = is_ink ? 0.42 : is_morel ? 0.45 : f == "bolete" ? 0.57 : 0.76;
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + i * golden, h = i ? 0.52 + 0.41 * b.rng() : 1, r = b.width * h;
    const V3 foot = polar(a, sqrt(double(i)) * b.width * 0.99);
    const Colour cap = b.varied(b.accent);
    if (f == "puff") {
      addPuffball(b, foot, h, r);
      continue;
    }
    if (f == "chanterelle") {
      addChanterelle(b, i, foot, a, h, r, cap);
      continue;
    }
    const double thick = (f == "bolete" ? 0.169 : is_ink ? 0.043 : 0.078) * h;
    const auto path = [&](double t) {
      return foot + polar(a) * (h * (0.09 * t + 0.046 * sin(t * PI))) + upward * (t * h * shaft);
    };
    b.sweep(path, [&](double t) { return thick * (1.25 - 0.58 * t + 0.16 * cos(t * 6)); }, b.base,
            {.rows = 9, .cols = b.close ? 18 : 12});
    if (f == "agaric")  // the ring around its stem
      b.sweep([&](double t) { return path(0.62 + 0.17 * t); }, [&](double t) { return thick * (2.06 - 1.22 * t); },
              b.base, {.rows = 4, .cols = 22,
                       .sculpt = [&](const V3& at, const V3&, double t, double x) {
                         return at + upward * (0.012 * h * sin(5 * x) * (1 - t));
                       },
                       .paint = [](double t, double, const Colour& c, const V3&) { return c * (1.12 - 0.12 * t); }});
    if (is_ink) addInkCap(b, i, path(1), h, r);
    else if (is_morel) addMorelCap(b, path(1), h, r, cap);
    else addWideCap(b, i, path(1), h, r, cap);
  }
}

// --- Timber -----------------------------------------------------------------

// Logs lie along x and stumps stand. Of a root plate only the roots are drawn.
class Timber {
 public:
  explicit Timber(Brush& brush);
  void addTrunk() const;
  void addBranches() const;
  void addMoss() const;

 private:
  double fissure(double a, double t) const;
  double edge(double a, double t) const;
  V3 ring(double a, double t, double share = 1) const;

  Brush& b_;
  const std::string_view form_;
  const bool is_hollow_, is_mossy_, is_log_, is_root_;
  V3 axis_ = upward, across_{1, 0, 0}, other_, start_;
  double radius_, length_ = 1, tear_ = 0.012;
  struct Knot {
    double angle, place, size;
  };
  std::vector<Knot> knots_;
};

Timber::Timber(Brush& brush)
    : b_(brush), form_(b_.form), is_hollow_(form_ == "hollow"), is_mossy_(form_ == "mossLog"),
      is_log_(form_ == "log" || is_hollow_ || is_mossy_), is_root_(form_ == "roots"), radius_(b_.width) {
  if (is_log_) {
    // The hollow log is turned so that its open end can be seen.
    const double yaw = is_hollow_ ? 0.85 : 0.13;
    axis_ = V3{1, 0, yaw}.normalized();
    across_ = V3{-yaw, 0, 1}.normalized();
    radius_ = 0.43;
    length_ = b_.width;
    tear_ = is_hollow_ ? 0.32 : 0.5;
    start_ = V3{0, radius_, 0} + axis_ * (-b_.width / 2);
    for (int i = 0; i < 5; i++) {
      const double angle = b_.rng() * tau, place = 0.1 + 0.8 * b_.rng();
      knots_.push_back({angle, place, 0.1 + 0.16 * b_.rng()});
    }
  } else if (is_root_) {
    radius_ = 0.21;
    length_ = 0.24;
    start_ = {0, 0.54, 0};
  } else if (form_ == "shattered") {
    tear_ = 0.37;
  }
  other_ = axis_.cross(across_);
}

double Timber::fissure(double a, double t) const {
  const double phase = 17 * a + 1.7 * sin(4 * a + t * 2) + 0.53 * sin(11 * a - 9 * t);
  return pow(0.5 + 0.5 * cos(phase), 4) * (0.78 + 0.22 * sin(8 * a + 9 * t));
}

double Timber::edge(double a, double t) const {
  double swelling = 0;
  for (const auto& [angle, place, size] : knots_) {
    const double da = std::atan2(sin(a - angle), cos(a - angle)), dt = (t - place) * length_;
    swelling += size * std::exp(-7 * da * da - 14 * dt * dt);
  }
  return radius_ * (is_log_ ? 1.1 - 0.3 * t + 0.05 * sin(5 * t + b_.phase) : 1) *
         (1 + swelling + 0.054 * sin(7 * a + 2 * t) + 0.028 * sin(15 * a) - 0.074 * fissure(a, t) +
          (is_log_ ? 0 : (0.36 + 0.22 * sin(5 * a)) * pow(1 - t, 4)));
}

V3 Timber::ring(double a, double t, double s) const {
  const double phase = b_.phase, reach = edge(a, t) * s;
  double end, bend = 0, sag = 0;
  if (is_log_) {
    // Uneven splinters: a few long shards, short fibres and one lower side.
    const auto shards = [&](double n, double q) { return abs(sin(n * a + q + 0.6 * sin(3 * a + q))); };
    const double jagged = 0.5 * pow(shards(2.5, phase), 3) + 0.3 * square(shards(6.5, 1.7 * phase)) +
                          0.2 * shards(14.5, phase) - 0.35 + 0.22 * sin(a + phase);
    end = tear_ * (0.45 + 0.55 * s) * (jagged * pow(t, 24) - jagged * pow(1 - t, 24));
    bend = 0.17 * sin(t * 3.3 + phase);
    sag = 0.1 * sin(t * PI) + 0.3 * radius_ * t;
  } else {
    end = tear_ * ((sin(5 * a) + 0.38 * cos(17 * a) + 0.26 * sin(27 * a)) * s * pow(t, 24));
  }
  return start_ + axis_ * (length_ * t + end) + across_ * (reach * cos(a) + bend) + other_ * (reach * sin(a) + sag);
}

void Timber::addTrunk() const {
  const Colour &base = b_.base, &accent = b_.accent;
  const bool close = b_.close;
  // The cut faces match the rings outside and inside, including the broken rim.
  const int cols = close ? 144 : 88;
  // Three lengths of bark keep its plates near their real proportions.
  const int pieces = is_log_ ? 3 : 1;
  const double groove = is_log_ && !is_hollow_ ? 0.2 : 0.66;
  for (int piece = 0; piece < pieces; piece++)
    b_.patch((close ? 45 : 27) / pieces, is_log_ ? (close ? 120 : 72) : cols, 0,
             [&](double u, double y) -> Brush::Dot {
               const double a = u * tau, s = (piece + y) / pieces, x = 1 - 2 * s;
               const double t = is_log_ ? clamp(0.5 - 0.5 * ((x > 0) - (x < 0)) * pow(abs(x), 0.7)) : s;
               return {ring(a, t), base * (1.11 + 0.19 * sin(9 * a + 3 * t) + 0.13 * sin(31 * a - 6 * t) -
                                           groove * fissure(a, t))};
             }, true);
  const double inner = is_hollow_ ? 0.8 : 0.006;
  if (is_hollow_)
    b_.patch(close ? 24 : 14, cols, 0, [&](double u, double t) -> Brush::Dot {
      return {ring(tau * u, t, inner * (1 - 0.05 * sin(5 * tau * u + 9 * t))),
              base.lerp(accent, 0.5) * (0.16 + 0.75 * pow(abs(2 * t - 1), 5))};
    }, true);
  const Colour wood = is_mossy_ ? Colour("#ab8964") : accent;
  for (const int end : {0, 1})
    b_.patch(close ? 36 : 22, cols, 3, [&](double u, double y) -> Brush::Dot {
      const double r = inner + (1 - inner) * y, a = u * tau;
      const double check = pow(max(0.0, cos(6 * a + 2 * sin(3 * a) + 0.56 * r)), 15);
      return {ring(a, end, r), wood.lerp(base, pow(r, 13)) * (0.92 + 0.12 * sin(64 * r + sin(5 * a) * r) +
                                                              0.062 * sin(33 * r) - 0.51 * pow(r, 3) * check)};
    }, true);
}

// Broken branches of a log, and the roots of everything else.
void Timber::addBranches() const {
  Brush& b = b_;
  const double width = radius_ * (is_root_ ? 0.61 : is_log_ ? 0.23 : 0.39);
  const double arch = is_root_ ? 0.087 : is_log_ ? 0.041 : -0.071;
  for (int i = 0; i < b.count; i++) {
    const double a = i * golden + b.phase, t = is_log_ ? 0.11 + 0.78 * b.rng() : 0.21 + b.rng() * 0.15;
    const V3 from = is_root_ ? start_ : ring(a, t, 0.66), side = polar(a + PI / 2);
    V3 end;
    if (is_root_) {
      const double reach = 0.53 + 0.48 * b.rng();
      end = {cos(a) * reach, 0.56 + 0.51 * sin(a), 0.5 * b.random()};
    } else if (is_log_) {
      const double place = t + 0.05 * b.random(), share = 1.3 + 0.7 * b.rng();
      end = ring(a, place, share) + upward * (0.1 + 0.3 * b.rng());
    } else {
      const double angle = a + 0.19 * b.random();
      end = polar(angle, radius_ * (1.65 + b.rng()), 0.005);
    }
    const double bend = b.random() * 0.105, girth = 0.72 + 0.5 * abs(sin(i * 2.7));
    const auto path = [&](double u) {
      return from.lerp(end, u) + side * (bend * sin(u * 7) * u) + upward * (arch * sin(u * PI));
    };
    const auto thickness = [&](double u) {
      return is_log_ ? width * (0.62 + 0.75 * pow(1 - u, 2.4)) * girth : width * (pow(1 - u, 1.37) + 0.043);
    };
    const int cols = b.close ? 20 : 13;
    b.sweep(path, thickness, b.varied(b.base),
            {.rows = b.close ? 22 : 16, .cols = cols,
             .sculpt = [](const V3& at, const V3& centre, double u, double x) {
               return at.lerp(centre, 0.083 * sin(5 * x + 4 * u));
             }});
    if (is_log_)
      b.bead(path(1), thickness(1), 0.05, b.base.lerp(b.accent, 0.7),
             {.axis = (path(1) - path(0.9)).normalized(), .rows = 5, .cols = cols,
              .shape = [](double, double x) { return 1 + 0.1 * sin(5 * x); }});
    for (int k = 0; is_root_ && k < 3; k++) {
      const double u = 0.33 + 0.19 * k, reach = 0.12 + 0.15 * b.rng();
      const V3 fork = path(u), tip = path(u + 0.26) + polar(a + k * golden) * reach + upward * (0.18 * b.random());
      const double rise = 0.071 * b.random();
      b.sweep([&](double v) {
        return fork.lerp(tip, v) + upward * (rise * sin(5 * v) * v) + side * (bend * sin(PI * v));
      }, [&](double v) { return thickness(u) * (0.46 - 0.43 * v); }, b.base, {.rows = 9, .cols = b.close ? 9 : 6});
    }
  }
}

// Moss is a continuous cushion that thins out down both flanks.
void Timber::addMoss() const {
  if (!is_mossy_) return;
  Brush& b = b_;
  // x is the angle from the top of the log.
  const auto cushion = [&](double x, double t) {
    const double a = -PI / 2 + x;
    const double patchy = sin(3.1 * x + 9 * t + b.phase) + sin(17 * t - 2.3 * x) + 0.7 * sin(31 * t + 5 * x + b.phase);
    return 0.075 + 0.022 * patchy - 0.05 * x * x + 0.012 * sin(9 * x + 40 * t) + 0.012 * sin(63 * t - 7 * a);
  };
  const auto point = [&](double x, double t, double share) {
    const V3 at = ring(-PI / 2 + x, t), centre = ring(-PI / 2 + x, t, 0.001);
    return at + (at - centre).normalized() * (max(-0.05, cushion(x, t)) * share);
  };
  for (int piece = 0; piece < 4; piece++)
    b.patch(b.close ? 30 : 20, b.close ? 44 : 28, 1, [&](double u, double y) -> Brush::Dot {
      const double x = 1.75 * (2 * u - 1), t = 0.015 + 0.965 * (piece + y) / 4, depth = clamp(cushion(x, t) * 9);
      return {point(x, t, 1), b.base.lerp(b.accent, 0.45 + 0.55 * depth) * (0.5 + 0.55 * depth)};
    });
  const int tufts = b.close ? 2600 : 1500;
  for (int i = 0; i < tufts; i++) {
    const double x = 1.35 * b.random(), t = 0.03 + 0.93 * b.rng();
    if (cushion(x, t) < 0.02) continue;
    const double dir = b.rng() * tau, length = 0.02 + 0.03 * b.rng(), rise = 0.03 + 0.035 * b.rng();
    b.blade(point(x, t, 0.9), dir, length, rise, 0.012, b.varied(b.accent), {.rows = 2, .cols = 1});
  }
}

void timber(Brush& b) {
  const Timber wood(b);
  if (b.form != "roots") wood.addTrunk();
  wood.addBranches();
  wood.addMoss();
}

// --- Litter -----------------------------------------------------------------

// Pairs of two long needles, matted most thickly in the middle.
void addNeedles(Brush& b) {
  for (int j = 0; j < 8; j++) {
    const double a = b.rng() * tau, reach = 0.93 * b.width * pow(b.rng(), 0.56);
    const V3 at = polar(a, reach, 0.03 + 0.04 * b.rng());
    const double dir = b.rng() * tau, length = 0.85 + 0.55 * b.rng();
    const Colour tint = b.varied(b.base.lerp(b.accent, b.rng()), 0.5);
    for (const int s : {-1, 1}) {
      const double turned = dir + s * (0.05 + 0.09 * b.rng()), rise = 0.03 * b.random();
      b.blade(at, turned, length, rise, 0.021, tint,
              {.rows = j % 3 ? 2 : 3, .cols = 1, .tile = 2, .arch = 0.05 * b.rng(), .curve = 0.12 * b.random(),
               .power = 0.3});
    }
  }
}

void addTwig(Brush& b, int i, const V3& at, double dir, double length, const Colour& colour) {
  const double r = 0.047;
  const V3 tip = at + polar(dir) * (length * 2.15) + upward * (r * b.random()), side = polar(dir + PI / 2);
  const auto path = [&](double t) {
    return at.lerp(tip, t) + side * (r * 1.6 * sin(7 * t + i) * sin(PI * t)) + upward * (r * sin(t * PI));
  };
  b.sweep(path, [&](double t) { return r * (1 - t * 0.76); }, colour, {.rows = 12, .cols = 9});
  for (int j = 0; j < 3; j++) {
    const V3 fork = path(0.31 + 0.22 * j), out = polar(dir + b.random());
    b.stem(fork, fork + out * (length * 0.73) + upward * (b.rng() * 0.31), r * 0.61, r * 0.1, b.base);
  }
}

void addDeadLeaf(Brush& b, const V3& at, double dir, double length, const Colour& colour) {
  const bool is_maple = b.form == "mapleLitter";
  b.stem(at, at + polar(dir) * -0.31, 0.018, 0.009, b.base);
  LeafStyle leaf{.rows = b.close ? 40 : 26, .cols = b.close ? 6 : 4, .arch = 0.115, .power = 0.6, .flare = 0.7,
                 .ripple = 0.097};
  // Rounded lobes of an oak with narrow notches, deepest at the middle of the leaf.
  leaf.edge = [](double t, double x) {
    return 0.36 + 0.64 * pow(abs(sin(13.4 * t + 0.35 + 0.3 * ((x > 0) - (x < 0)))), 0.62);
  };
  if (is_maple) {
    leaf.rows = b.close ? 26 : 17;
    leaf.cols.reset();
    leaf.power = 0.72;
    leaf.flare = 0;
    leaf.edge = [](double t, double x) { return 0.78 + 0.207 * cos(28 * t + 0.86 * x); };
  }
  for (int k = is_maple ? -2 : 0; k <= (is_maple ? 2 : 0); k++) {
    const double rise = 0.082 * b.random();
    leaf.twist = b.random() * 0.64;
    b.blade(at, dir + k * 0.72, length * (is_maple ? 1 - 0.13 * abs(k) : 1.57), rise, is_maple ? 0.25 : 0.49, colour,
            leaf);
  }
}

void litter(Brush& b) {
  const std::string_view f = b.form;
  for (int i = 0; i < b.count; i++) {
    const double a = i * golden + b.phase, dir = b.rng() * tau;
    const double reach = (f == "cones" ? 1.27 : b.width) * sqrt(double(i) / b.count) * (0.78 + 0.22 * b.rng());
    const V3 at = polar(a, reach, b.rng() * 0.074);
    const Colour c = b.varied(b.base.lerp(b.accent, b.rng()));
    const double length = 0.65 + b.rng() * 0.44;
    if (f == "cones") {
      // The first cone stands propped up. The others lie on their sides.
      const V3 axis = polar(dir, i ? 1 : 0.42, i ? 0.13 : 0.9).normalized();
      const double girth = 0.33 * (0.92 + 0.16 * b.rng());
      addCone(b, {at.x, i ? girth * 0.72 : 0.03, at.z}, axis, 1.02 * length + 0.1, girth);
    } else if (f == "acorns") {
      addAcorn(b, at, polar(a + 0.38 * sin(dir), 1, i % 3 ? 0.12 : 0.55).normalized(), 0.78 + 0.18 * b.rng());
    } else if (f == "husks") {
      const V3 axis = polar(dir, i % 2 ? 0.8 : 0.3, i % 2 ? 0.5 : 0.95).normalized();
      const double size = 0.95 + 0.15 * b.rng();
      addHusk(b, {at.x, 0.24 * axis.y + 0.27 * (1 - axis.y), at.z}, axis, size, b.rng() * tau);
    } else if (f == "needles") {
      addNeedles(b);
    } else if (f == "twigs") {
      addTwig(b, i, at, dir, length, c);
    } else if (f == "ribbons") {
      const double twist = b.random() * 4, curve = 1.2 * b.random();
      b.blade(at, dir, length * 2.8, 0.053, 0.188, c,
              {.rows = b.close ? 36 : 24, .cols = 8, .tile = 0, .arch = 0.14, .curve = curve, .twist = twist,
               .power = 0.27, .ripple = 0.23,
               .edge = [](double t, double x) { return 1 + 0.13 * sin(31 * t + 3 * x); }});
    } else {
      addDeadLeaf(b, at, dir, length, c);
    }
  }
}

}  // namespace

Form forestFloorForm(const Row& nature) {
  if (isOneOf(nature.text("form"), {"oyster", "shelf"})) return brackets;
  if (nature.is("kind", "fungus")) return fungi;
  if (nature.is("kind", "debris")) return nature.text("traits").starts_with("deadwood") ? timber : litter;
  return nullptr;
}

}  // namespace treegen
