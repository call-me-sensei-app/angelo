#include "nature/sheets.hpp"

namespace treegen {

using std::cos, std::max, std::min, std::pow, std::sin, std::sqrt;

// The folds grow toward a rounded margin, so neighbouring sheets read as ruffles and never as pointed blades.
void addRuffle(Brush& b, const V3& root, double angle, double size, const RuffleStyle& style) {
  const V3 side = polar(angle + PI / 2);
  const double seed = style.seed;
  b.patch(style.rows, style.cols, style.tile, [&](double u, double t) -> Brush::Dot {
    const double x = 2 * u - 1, turn = x * style.spread, k = pow(t, 0.85);
    const double lobe = 0.06 * sin(5 * x + seed) + 0.035 * sin(11 * x - seed);
    const double r = size * k * (0.78 + 0.22 * cos(1.45 * x) + lobe * k), lift = style.rise - style.curl * k * k;
    const V3 out = polar(angle, cos(lift), sin(lift)), n = polar(angle, -sin(lift), cos(lift));
    const double wave = sin(style.waves * PI * x + seed + 1.2 * k) * pow(k, 1.7) +
                        0.42 * sin((style.waves * 2 + 1) * PI * x - 1.7 * seed) * pow(k, 4) +
                        0.35 * sin(4 * k + seed) * k;
    return {root + side * (sin(turn) * r) + out * (cos(turn) * r + size * 0.02) + n * (size * style.fold * wave),
            style.paint(k, x, wave)};
  });
}

namespace {

constexpr int levels = 3;  // of forks

// One strap that keeps its width and forks again and again, with a raised midrib and paired air bladders set into the
// blade. The two arms of a fork start on the two halves of the edge they grow from, so the blade reads as one sheet.
void addStrap(Brush& b, const V3& from, const V3& direction, const V3& face, double lean, double length, double start,
              double w, int depth, const Colour& tint) {
  const bool is_last = !depth;
  const double twist = 0.35 * b.random(), bow = length * 0.09;
  const V3 side = direction.cross(face).normalized(), end = (direction + side * lean).normalized();
  const auto path = [&](double t) {
    return from + direction * (length * (t - 0.5 * t * t)) + end * (length * 0.5 * t * t) +
           face * (bow * sin(PI * t) * t);
  };
  struct Axes {
    V3 along, across, normal;
  };
  const auto axesAt = [&](double t) -> Axes {
    const V3 along = t == 0 ? direction : (path(min(1.0, t + 0.01)) - path(max(0.0, t - 0.01))).normalized();
    const V3 across = along.cross(face).normalized(), normal = across.cross(along);
    const double q = twist * t * t;
    return {along, across * cos(q) + normal * sin(q), normal * cos(q) + across * -sin(q)};
  };
  const double blister = depth && depth < levels ? 0.62 : -1;
  const auto wide = [&](double t) {
    const double k = min(1.0, t * 2.6), body = start + (w - start) * k * k * (3 - 2 * k);
    if (is_last) return body * (1 + 0.3 * sin(PI * min(1.0, t * 1.2)) * t) * sqrt(max(0.0004, 1 - pow(t, 9)));
    const double swell = blister > 0 ? 0.24 * std::exp(-square((t - blister) * 6)) : 0;
    return body * (1 + 0.45 * pow(t, 4) + swell);
  };
  // The tone follows the distance from the holdfast and never jumps at a fork.
  const auto age = [&](double t) { return (levels - depth + t) / (levels + 1); };
  const auto tone = [&](double t) { return tint.lerp(b.accent, 0.12 + 0.62 * pow(age(t), 1.5)); };
  Axes axes;
  V3 middle;
  double half = 0;
  b.patch(b.close ? 10 : is_last ? 7 : 5, b.close ? 8 : 4, 1, [&](double u, double t, int, int i) -> Brush::Dot {
    const double x = 2 * u - 1, s = is_last ? 1 - pow(1 - t, 1.6) : t, rib = 1 - x * x;
    if (!i) {
      axes = axesAt(s);
      middle = path(s);
      half = wide(s);
    }
    const double free = is_last ? min(1.0, 3 * s) : min({1.0, 4 * s, 4 * (1 - s)});
    const double bulge = 0.2 * rib * rib + 0.1 * sin(9 * s + 5 * x) * x * x + (is_last ? 0.22 * s * rib : 0);
    return {middle + axes.across * (x * half) + axes.normal * (w * free * bulge),
            tone(s) * (0.8 + 0.26 * age(s) - 0.12 * free * pow(rib, 4))};
  });
  if (blister > 0) {
    const Axes at = axesAt(blister);
    for (const int sign : {-1, 1})
      b.bead(path(blister) + at.across * (sign * w * 0.68) + at.along * (sign * w * 0.12), w * 0.68, w * 0.98,
             tone(blister).lerp(b.accent, 0.8) * 1.35, {.axis = at.along, .rows = 5, .cols = 7});
  }
  if (is_last) return;
  const V3 tip = path(1);
  const Axes edge = axesAt(1);
  const double share = wide(1) / 2;
  for (const int sign : {-1, 1}) {
    const double slope = sign * (0.42 + 0.3 * b.rng()), reach = length * (0.76 + 0.2 * b.rng());
    addStrap(b, tip + edge.across * (sign * share), edge.along, edge.normal, slope, reach, share, w * 0.92, depth - 1,
             tint);
  }
}

}  // namespace

// Fucus.
void bladderwrack(Brush& b) {
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + i * tau / b.count + 0.4 * b.random(), open = 0.12 + 0.55 * b.rng();
    const double lean = 0.25 * b.random(), length = 0.22 + 0.08 * b.rng();
    // Each plant narrows to a short stipe above the holdfast.
    const double w = b.width * 0.68;
    addStrap(b, polar(a, 0.025), polar(a, sin(open), cos(open)), polar(a, -cos(open), sin(open)), lean, length, w * 0.3,
             w, levels, b.varied(b.base));
  }
}

// Macrocystis: flexible stipes bend over in the current. Every blade leaves its own pear-shaped float and trails
// downstream.
void giantKelp(Brush& b) {
  // The holdfast is a tangled cone of forked roots under the bundle.
  b.bead({0, 0.012, 0}, 0.05, 0.034, b.base * 0.62, {.rows = 4, .cols = 9});
  for (int i = 0; i < 26; i++) {
    const double a = i * golden;
    const V3 from = polar(a, 0.03, 0.045 * b.rng());
    const double turned = a + 0.7 * b.random();
    const V3 to = polar(turned, 0.085 + 0.045 * b.rng());
    b.sweep([&](double t) { return from.lerp(to, t) + upward * (0.022 * sin(PI * t)); },
            [](double t) { return 0.0075 * (1 - 0.6 * t); }, b.base * (0.62 + 0.25 * b.rng()), {.rows = 3, .cols = 4});
  }
  const V3 current = polar(b.phase + 0.8);
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + i * golden, l = 0.76 + 0.24 * b.rng();
    const V3 foot = polar(a, sqrt(double(i) / b.count) * 0.045, 0.02);
    const double spread = 0.05 + 0.12 * b.rng(), reach = 0.15 + 0.14 * b.rng();
    // Stipes rise in a loose bundle and lie over into a canopy at the surface.
    const auto path = [&](double t) {
      const double arch = clamp((t - 0.8) / 0.2);
      return foot + upward * (l * (t - 0.1 * arch * arch)) +
             polar(a) * (spread * sin(PI * 0.5 * t) + reach * pow(arch, 1.6)) +
             polar(a + PI / 2) * (0.022 * sin(t * 9 + i * 2)) + current * (0.05 * t * t);
    };
    b.sweep(path, [](double t) { return 0.0055 * (1 - 0.5 * t); }, b.base.lerp(b.accent, 0.4), {.rows = 19, .cols = 5});
    constexpr int n = 20;
    for (int j = 1; j <= n; j++) {
      const double t = min(1.0, (j + 0.4 * b.random()) / n);
      // Blades leave on alternating sides while the stipe slowly twists.
      const double angle = a + 1.9 * t + j % 2 * PI + 0.45 * b.random();
      const V3 out = polar(angle, 1, 0.35).normalized(), side = polar(angle + PI / 2), afloat = path(t) + out * 0.022;
      b.bead(afloat, 0.0105, 0.023, b.accent,
             {.axis = out, .rows = 5, .cols = 6, .shape = [](double z, double) { return 1 - 0.3 * z; }});
      const double length = (0.25 - 0.1 * pow(t, 3)) * (0.8 + 0.35 * b.rng()), dip = 0.3 + 0.5 * b.rng(),
                   phase = b.rng() * tau;
      const V3 start = afloat + out * 0.02;
      const Colour tint = b.varied(b.base.lerp(b.accent, 0.2 + 0.35 * t));
      LeafStyle leaf{.rows = 11, .cols = 4, .fold = 0.12, .power = 0.42, .ripple = 0.3};
      // Each blade lifts from its float, then its free end sinks.
      leaf.mid = [&](double q) {
        return start + polar(angle) * (length * (0.88 * q - 0.18 * q * q)) +
               upward * (length * (0.3 * q - dip * q * q) + 0.012 * sin(6 * q + phase) * q) +
               current * (length * 0.18 * q * q) + side * (0.02 * sin(6 * q + phase) * q);
      };
      leaf.axis = (upward + side * (0.7 * b.random())).normalized();
      leaf.twist = 0.9 * b.random();
      b.blade(start, angle, length, 0, b.width * 0.68, tint, leaf);
    }
  }
}

}  // namespace treegen
