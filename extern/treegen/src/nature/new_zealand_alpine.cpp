// New Zealand herbs of the high country, the subantarctic and the Chatham Islands. Every plant is drawn in metres
// around the origin. Ported from nature/new-zealand-alpine.js.
#include "nature/forms.hpp"
#include "nature/organs.hpp"
#include "nature/parts.hpp"
#include "plants/surfaces.hpp"

namespace treegen {

using std::abs, std::cos, std::exp, std::floor, std::log, std::max, std::min, std::pow, std::sin, std::sqrt;

namespace {

// Pale petals and felt pass skylight. Without this lift their shaded sides only pick up the warm bounce of the ground
// and turn beige.
Colour lit(const Colour& c) {
  const double pale = clamp((min({c.r, c.g, c.b}) / max({c.r, c.g, c.b, 1e-4}) - 0.45) / 0.35);
  return {c.r * (1 + 0.12 * pale), c.g * (1 + 0.2 * pale), c.b * (1 + 0.38 * pale)};
}

const Colour white, gold("#f6b81d"), felt = lit(Colour("#dfe5df"));
// Shaded undersides need a cooler felt to read as white.
const Colour back = Colour("#bfdaf0") * 1.25;

// A soft shadow along the margin separates overlapping petals.
Colour rimmed(double t, double x, const Colour& c) { return c * (1 - 0.17 * pow(abs(x), 4) - 0.1 * pow(1 - t, 3)); }

Brush::Path line(const V3& from, const V3& to) {
  return [=](double t) { return from.lerp(to, t); };
}

bool isOdd(double x) { return std::fmod(rounded(x), 2) != 0; }

// Rays, a domed disc of small florets and a cup of bracts below.
struct DaisyStyle {
  int rays;
  double width;
  Colour tint, disc, heart;
  double size, dome = 0.12, rise = 0.12, droop = 0.12;
  Colour bract;
  int florets = 40, rows = 3, layers = 1;
};
void addDaisy(Brush& b, const V3& at, const V3& axis, double r, const DaisyStyle& o) {
  const Frame ring(axis);
  const double q = r * o.size, spin = b.rng() * tau;
  b.bead(at + axis * (-0.1 * r), q * 1.02, r * 0.2, o.bract, {.axis = axis, .rows = 4, .cols = 9, .tile = 0});
  for (int i = 0; i < o.rays; i++) {
    const double a = spin + (i + 0.3 * b.random()) * tau / o.rays;
    const V3 out = ring(a), side = ring(a + PI / 2);
    const double low = i % 2 ? 0 : 0.035;
    const double length = (r - 0.8 * q) * (0.93 + 0.1 * b.rng()) * (o.layers > 1 && i % 2 ? 0.84 : 1);
    const double lift = o.rise + low + 0.06 * b.random(), roll = 0.35 * b.random();
    const Colour c = b.varied(o.tint, 0.12);
    b.patch(o.rows, 2, 2, [&](double u, double t) -> Brush::Dot {
      const double x = 2 * u - 1;
      const double w = o.width * r * (0.42 + 0.58 * sin(PI * min(1.0, 0.12 + 0.6 * t))) * (t == 1 ? 0.62 : 1);
      const double run = 0.8 * q + length * t - (t == 1 ? 0.05 * r * x * x : 0);
      return {at + out * run + side * (x * w) +
                  axis * (r * (lift * t - o.droop * t * t + 0.02) + w * (0.25 * x * x + roll * x * t)),
              c * (0.93 + 0.12 * t)};
    });
  }
  b.bead(at + axis * (0.02 * r), q, r * o.dome, o.heart, {.axis = axis, .rows = 5, .cols = 10});
  for (int i = 0; i < o.florets; i++) {
    const double k = sqrt((i + 0.5) / o.florets);
    const V3 p = at + ring(i * golden) * (q * 0.96 * k) +
                 axis * (r * (0.02 + o.dome * sqrt(max(0.0, 1 - k * k * 0.94))));
    b.patch(1, 5, 2, [&](double u, double t) -> Brush::Dot {
      return {p + ring(-u * tau) * (q * (t > 0 ? 0.15 : 0.02)) + axis * (r * 0.06 * t),
              t > 0 ? o.disc * (0.9 + 0.25 * b.rng()) : o.heart * 0.7};
    }, true);
  }
}

// One fused corolla of five lobes. The rows run out of the tube and over the open limb, and every lobe has its own
// sinus, shoulders and tip in the columns.
struct LimbStyle {
  double cut, blunt, depth, curl = 0;
  int rows, seg;
  Colour throat, mid, rim;
  std::optional<Colour> vein{};
  double tube, bell = 1;
};
void addLimb(Brush& b, const V3& at, const V3& axis, double r, const LimbStyle& o) {
  constexpr int lobes = 5;
  const double spin = b.rng() * tau;
  const Frame ring(axis);
  b.patch(o.rows, lobes * o.seg, 2, [&](double u, double t, int, int i) -> Brush::Dot {
    const double w = abs(sin(lobes * u * tau / 2));
    const double edge = 1 - o.cut * (1 - pow(w, o.blunt)) * pow(min(1.0, t * 1.05), 1.5);
    const double reach = r * (o.tube + (1 - o.tube) * pow(t, o.bell)) * edge;
    const V3 place = at + ring(spin + u * tau) * reach +
                     axis * (r * o.depth * (pow(t, 0.7) - o.curl * pow(t, 3)) - r * 0.05 * (1 - w) * t);
    Colour c = t < 0.42 ? o.throat.lerp(o.mid, t / 0.42) : o.mid.lerp(o.rim, (t - 0.42) / 0.58);
    if (o.vein && i % o.seg == o.seg / 2 && t > 0.1 && t < 0.95) c = c.lerp(*o.vein, 0.42);
    return {place, c * (0.95 + 0.08 * t)};
  }, true);
}

void addButtercup(Brush& b, const V3& at, const V3& axis, double r, const Colour& tint) {
  const Frame ring(axis);
  const double spin = b.rng() * tau;
  const int n = 9 + int(b.rng() * 3);
  for (int k = 0; k < 5; k++)
    addSheet(b, at, ring(spin + k * tau / 5), r * 0.55, r * 0.17, b.base.lerp(Colour("#dfe6b4"), 0.5),
             {.axis = axis, .from = 1.3, .to = 1.7, .tile = 0, .cols = 2, .rows = 3});
  // Broad wedge petals overlap in two rows and end in a smooth, full curve.
  for (int i = 0; i < n; i++) {
    const double a = spin + (i + 0.2 * b.random()) * tau / n;
    const int inner = i % 2;
    const double from = 1.12 - 0.2 * inner;
    const V3 foot = at + axis * (0.03 * r * (1 + inner));
    const double length = r * (inner ? 0.94 : 1.04) * (0.96 + 0.08 * b.rng()), w = r * 0.45;
    const double to = from + 0.36 + 0.14 * b.random();
    SheetStyle petal{.axis = axis, .from = from, .to = to, .widest = 0.7, .narrow = 0.2, .tip = 0.46, .cup = 0.2,
                     .twist = 0.12 * b.random(), .tile = 2, .cols = 4, .rows = 8};
    petal.light = {0.97, 1.06};
    petal.paint = [yellow = Colour("#f1ec7a")](double t, double x, const Colour& c) {
      return (rimmed(t, x, c) * (1 - 0.05 * abs(sin(9 * x)) * (1 - t))).lerp(yellow, 0.7 * max(0.0, 1 - 3.4 * t));
    };
    addSheet(b, foot, ring(a), length, w, tint, petal);
    // A cool sheet below keeps the shaded back of the petal white.
    petal.light = {0.96, 1.04};
    petal.paint = {};
    petal.relief = [](double, double) { return -0.035; };
    addSheet(b, foot, ring(a), length * 0.995, w * 0.99, back * 1.18, petal);
  }
  b.bead(at + axis * (0.14 * r), r * 0.17, r * 0.2, Colour("#8fb338"), {.axis = axis, .rows = 5, .cols = 8});
  addStamens(b, at + axis * (0.05 * r), axis, 46, r * 0.48, r * 0.34, Colour("#fff27a") * 1.9,
             {.anther = Colour("#ffe02a") * 2.2, .width = r * 0.042, .inner = 0.42});
}

// Mount Cook lily: saucer leaves on stalks below branched sprays of white.
void lyallii(Brush& b) {
  const Colour accent = lit(b.accent), pale("#c9dba0"), stalk = b.base.lerp(Colour("#a9c06a"), 0.5);
  for (int i = 0; i < b.count; i++) {
    const double q = sqrt((i + 0.4) / b.count), a = b.phase + i * golden;
    const double r = b.width * (0.72 + 0.42 * b.rng()) * (0.85 + 0.2 * q), h = 0.38 - 0.24 * q + 0.09 * b.rng();
    const V3 hub = polar(a, 0.05 + 0.36 * q, h);
    addPetiole(b, polar(a, 0.09 * q), hub, 0.0065, stalk, {.bow = 0.1, .taper = 0.7});
    // The dish faces up and outwards, and the stalk meets it behind the middle.
    const double facing = a + 0.7 * b.random();
    const V3 axis = polar(facing, 0.35 + 0.75 * q * b.rng() + 0.1, 1).normalized();
    const V3 out = polar(std::atan2(axis.z, axis.x)), forward = (out + axis * -out.dot(axis)).normalized();
    const V3 side = forward.cross(axis);
    const Colour tint = b.varied(b.base, 0.22);
    const double cup = 0.26 + 0.24 * b.rng(), sway = b.rng() * tau, notch = i % 3 == 0 ? 0.3 : 0.1;
    b.patch(7, 48, 1, [&](double u, double t, int, int k) -> Brush::Dot {
      const double g = u * tau, s = pow(t, 0.85), behind = pow(max(0.0, -cos(g)), 40);
      const double reach = r * s * (1 + 0.22 * cos(g)) * (1 - notch * behind * t) *
                           (1 + (k % 2 ? -0.014 : 0.014) * pow(t, 6));
      const double z = r * (cup * s * s + 0.05 * s * s * sin(3 * g + sway) + 0.028 * s * s * sin(5 * g + 2 * sway) -
                            (k % 4 == 0 ? 0.016 * (1 - s) * s * 4 : 0) - 0.12 * pow(1 - s, 6));
      const double light = 0.8 * pow(1 - s, 5) + (k % 4 == 0 ? 0.3 * (1 - s) : 0) + (t == 1 ? 0.22 : 0);
      return {hub + forward * (reach * cos(g)) + side * (reach * sin(g)) + axis * z,
              (tint * (0.86 + 0.2 * s)).lerp(pale, light)};
    }, true);
  }
  // Every stem forks from a collar of toothed bracts into stalked flowers.
  const auto addCollar = [&](const V3& at, int n, double size, double spin) {
    for (int k = 0; k < n; k++)
      addSheet(b, at, spin + k * tau / n, size, size * 0.42, b.base,
               {.from = 0.9, .to = 1.6, .widest = 0.6, .narrow = 0.5, .tip = 0.45, .cup = 0.25, .tooth = 0.2,
                .rows = 9});
  };
  constexpr int heads = 5;
  for (int i = 0; i < heads; i++) {
    const double a = b.phase + 0.6 + i * golden;
    const V3 top = polar(a, 0.09 + 0.17 * sqrt(double(i) / heads), 0.66 - 0.055 * i);
    const auto path = addPetiole(b, polar(a, 0.05), top, 0.0085, stalk,
                                 {.bow = 0.02, .taper = 0.7, .rows = 8, .cols = 7});
    addCollar(path(0.55), 1, 0.11, a + 1);
    addCollar(top, 3, 0.075, a);
    const int n = 7 - i % 2;
    for (int k = 0; k < n; k++) {
      const double g = a + 0.4 + k * golden, q = sqrt(double(k) / n);
      const V3 end = top + polar(g, 0.035 + 0.115 * q, 0.19 - 0.13 * q + 0.03 * b.rng());
      const auto stem = addPetiole(b, top, end, 0.0042, stalk, {.bow = 0.1, .taper = 0.75, .rows = 5, .cols = 5});
      if (k == 2) addCollar(stem(0.5), 2, 0.035, g);
      const V3 axis = (polar(g, 0.35 + 0.75 * q, 1) + polar(1.2, 0.35)).normalized();
      if (k == n - 1) b.bead(end, 0.012, 0.014, b.base.lerp(Colour("#dfe6b4"), 0.6),
                             {.axis = axis, .rows = 5, .cols = 8});
      else addButtercup(b, end, axis, 0.037 + 0.005 * b.rng(), accent);
    }
  }
}

// Chatham Island forget-me-not: rhubarb-sized, glossy leaves with sunken veins that sweep from the base to the tip.
void hortensia(Brush& b) {
  constexpr int ribs = 11;
  const Colour blue = lit(b.accent), stalk = b.base.lerp(Colour("#b7c96b"), 0.55);
  const auto vein = [](double x) { return abs(sin(ribs * PI * (x + 1) / 2)); };
  for (int i = 0; i < b.count; i++) {
    const double q = sqrt((i + 0.35) / b.count), a = b.phase + i * golden;
    const double length = b.width * (0.72 + 0.4 * q + 0.12 * b.random());
    const V3 at = polar(a, 0.05 + 0.2 * q, 0.31 - 0.18 * q + 0.05 * b.rng());
    addPetiole(b, polar(a, 0.05 * q), at, 0.011, stalk, {.taper = 0.7, .cols = 7, .sheath = 0.5});
    const double from = 0.55 + 0.6 * q + 0.15 * b.random(), direction = a + 0.25 * b.random();
    addSheet(b, at, direction, length, length * 0.53, b.base,
             {.from = from, .to = from + 1.05, .widest = 0.36, .narrow = 0.66, .tip = 0.66, .cup = 0.12, .fold = 0.22,
              .back = 0.24, .corner = 2, .wave = 0.07, .waves = 1.4, .twist = 0.25 * b.random(), .cols = ribs * 4,
              .rows = 14, .light = {0.86, 1.04}, .rib = 0,
              .paint = [&](double t, double x, const Colour& c) {
                return c.lerp(stalk, abs(x) < 0.03 ? 0.6 * (1 - t) : 0) * (0.72 + 0.36 * pow(vein(x), 0.6));
              },
              .relief = [&](double t, double x) {
                return 0.05 * pow(vein(x), 0.7) * sqrt(sin(PI * min(1.0, t * 1.02 + 0.03)));
              }});
  }
  const Colour pale("#f0f4ff"), eye("#2a2468");
  for (int i = 0; i < 6; i++) {
    const double a = b.phase + 1 + i * golden, q = sqrt((i + 0.2) / 6);
    const V3 top = polar(a, 0.04 + 0.2 * q, 0.47 - 0.09 * q + 0.04 * b.rng());
    const auto path = addPetiole(b, polar(a, 0.03), top, 0.009, stalk, {.bow = 0.03, .rows = 7, .cols = 7});
    for (int k = 0; k < 3; k++)
      addSheet(b, path(0.75 + 0.08 * k), a + 1 + k * golden, 0.1, 0.03, b.base,
               {.from = 0.8, .to = 1.5, .tip = 0.8, .rows = 6});
    const V3 axis = polar(a, 0.45 * q + 0.1, 1).normalized(), heart = top + axis * 0.028;
    const Frame ring(axis);
    constexpr int n = 58;
    const double radius = 0.053 + 0.01 * b.rng();
    for (int k = 0; k < n; k++) {
      const double z = 1 - 1.32 * (k + 0.5) / n;
      const V3 d = (ring(k * golden) * sqrt(max(0.0, 1 - z * z)) + axis * z).normalized();
      const V3 at = heart + d * (radius * (0.94 + 0.13 * b.rng()));
      if (k % 2 == 0) addHair(b, line(top + axis * 0.012, at + d * -0.004), 0.0032, stalk, {.rows = 1, .taper = 0.3});
      if (k % 13 == 6) {
        b.bead(at, 0.0036, 0.0046, blue.lerp(stalk, 0.4), {.axis = d, .rows = 3, .cols = 5});
        continue;
      }
      const double r = 0.0106 + 0.0016 * b.rng(), glow = 0.95 + 0.35 * b.rng();
      addLimb(b, at, (d + ring(k) * 0.12).normalized(), r,
              {.cut = 0.32, .blunt = 0.55, .depth = 0.16, .rows = 3, .seg = 4, .throat = eye,
               .mid = blue.lerp(pale, 0.12) * glow, .rim = blue.lerp(pale, 0.86), .tube = 0.05});
      b.bead(at + d * 0.001, 0.0014, 0.0014, Colour("#ffe9a0"), {.axis = d, .rows = 2, .cols = 4});
    }
  }
}

void addLilyStar(Brush& b, const V3& at, const V3& axis, double r, const Colour& tint) {
  const Frame ring(axis);
  const double spin = b.rng() * tau;
  for (int i = 0; i < 6; i++)
    addSheet(b, at, ring(spin + i * tau / 6), r, r * (i % 2 ? 0.27 : 0.17), tint,
             {.axis = axis, .from = 0.95, .to = 1.95, .widest = 0.45, .narrow = 0.4, .tip = 0.9, .fold = 0.15,
              .tile = 2, .cols = 2, .rows = 5, .light = {0.95, 1.06}});
  for (int i = 0; i < 6; i++) {
    const V3 d = ring(spin + (i + 0.5) * tau / 6);
    const auto path = [&](double t) { return at + axis * (r * 0.85 * t) + d * (r * (0.1 + 0.16 * sin(PI * t))); };
    // Woolly filaments are purple below and yellow towards the anther.
    addHair(b, [&](double t) { return path(0.5 * t); }, r * 0.075, Colour("#a988b8"), {.rows = 1, .taper = 0});
    addHair(b, [&](double t) { return path(0.45 + 0.5 * t); }, r * 0.17, Colour("#f8b714"), {.rows = 1, .taper = 0.4});
  }
}

// Rengarenga: broad arching straps and airy sprays of nodding white stars.
void cirratum(Brush& b) {
  constexpr int crowns = 5;
  const Colour accent = lit(b.accent), stalk = b.base.lerp(Colour("#a5b66a"), 0.4), dusk("#8a5d6e");
  for (int i = 0; i < b.count; i++) {
    const int k = i % crowns;
    const V3 crown = polar(b.phase + k * golden, k ? 0.13 : 0);
    const double a = b.phase + k + i / crowns * golden, inner = double(i) / b.count;
    const double length = 0.55 * (0.72 + 0.4 * b.rng()) * (1 - 0.25 * inner);
    const double from = 0.75 - 0.55 * inner + 0.12 * b.random(), w = b.width * (0.85 + 0.3 * b.rng());
    const double to = from + 1.25 + 0.35 * b.rng(), twist = 0.35 * b.random(), curve = 0.08 * b.random();
    addSheet(b, crown + polar(a) * 0.012, a, length, w, b.base,
             {.from = from, .to = to, .widest = 0.52, .narrow = 0.5, .tip = 0.85, .cup = 0, .fold = 0.3, .wave = 0.12,
              .waves = 1.6, .twist = twist, .curve = curve, .rows = 12, .rib = 0.22});
  }
  for (int i = 0; i < 4; i++) {
    const double a = b.phase + 0.8 + i * golden, h = 0.88 - 0.07 * i;
    const V3 foot = polar(b.phase + i * golden, i ? 0.11 : 0);
    const auto path = [&](double t) { return foot + polar(a, 0.13 * t * t + 0.01, h * t); };
    b.sweep(path, [](double t) { return 0.0052 - 0.0034 * t; }, stalk, {.rows = 11, .cols = 6});
    for (int k = 0; k < 14; k++) {
      const double t = 0.45 + 0.53 * (k / 13.0), g = a + k * golden, reach = 0.19 * (1.25 - t) * 1.6;
      const V3 at = path(t), end = at + polar(g, reach, reach * 0.75);
      const auto twig = [&](double s) { return at.lerp(end, s) + upward * (0.18 * reach * sin(PI * s)); };
      b.sweep(twig, [](double s) { return 0.0021 - 0.0012 * s; }, stalk.lerp(dusk, 0.35), {.rows = 4, .cols = 4});
      addSheet(b, at, g, 0.05 * (1.4 - t), 0.005, stalk, {.from = 0.4, .to = 1, .cols = 2, .rows = 3});
      const int n = 7 + int(rounded((1 - t) * 6));
      for (int j = 0; j < n; j++) {
        const V3 root = twig(0.3 + 0.7 * (j + 1) / n);
        const double d = g + (j % 2 ? 1 : -1) * (0.7 + 0.5 * b.rng()), hang = 0.014 + 0.014 * b.rng();
        const V3 tip = root + polar(d, hang, -0.4 * hang);
        addHair(b, [&](double x) { return root.lerp(tip, x) + upward * (0.35 * hang * sin(PI * x)); }, 0.0016, dusk,
                {.taper = 0.2});
        const V3 axis = polar(d, 0.7, -0.62 + 0.3 * b.random()).normalized();
        if ((j + k) % 5 > 1) {
          const double size = 0.0105 + 0.004 * b.rng();
          b.bead(tip + axis * (size * 0.9), 0.0034, size, accent,
                 {.axis = axis, .rows = 5, .cols = 6, .tile = 2,
                  .paint = [&](double q, double, const Colour& c, const V3&) {
                    return (c * (0.95 + 0.06 * q)).lerp(dusk, 0.4 * max(0.0, 1 - 4 * q));
                  }});
        } else {
          addLilyStar(b, tip, axis, 0.0215, accent);
        }
      }
    }
  }
}

// Libertia ixioides: a stiff fan tussock, amber along the midribs, with three-petalled white flowers and round golden
// capsules.
void ixioides(Brush& b) {
  const Colour accent = lit(b.accent), amber("#dc8a2c"), wood("#8a4a2c");
  for (int i = 0; i < b.count; i++) {
    const double q = sqrt((i + 0.3) / b.count), a = b.phase + i * golden, length = 0.42 * (0.7 + 0.42 * b.rng());
    const double from = 0.08 + 0.5 * q + 0.1 * b.random(), warm = pow(b.rng(), 1.6);
    const double w = b.width * (0.8 + 0.4 * b.rng()), to = from + 0.35 + 0.75 * b.rng() * q;
    addSheet(b, polar(a, 0.07 * q), a, length, w, b.base,
             {.from = from, .to = to, .widest = 0.3, .narrow = 0.8, .tip = 1.1, .cup = 0, .fold = 0.5,
              .twist = 0.5 * b.random(), .cols = 2, .rows = 8, .rib = 0,
              .paint = [&](double t, double x, const Colour& c) {
                return c.lerp(amber, (abs(x) < 0.1 ? 0.55 : 0.12) * warm + 0.62 * warm * pow(t, 3));
              }});
  }
  for (int i = 0; i < 7; i++) {
    const double a = b.phase + 1 + i * golden, h = 0.44 - 0.022 * i;
    const V3 foot = polar(a, 0.03);
    const auto path = [&](double t) { return foot + polar(a, 0.13 * t * t, h * t); };
    b.sweep(path, [](double t) { return 0.0028 - 0.0014 * t; }, b.base.lerp(wood, 0.6), {.rows = 8, .cols = 5});
    for (int k = 0; k < 6; k++) {
      const V3 at = path(0.52 + 0.095 * k);
      const double g = a + k * golden;
      addSheet(b, at, g, 0.035, 0.004, amber, {.from = 0.3, .to = 0.8, .cols = 2, .rows = 3});
      for (int j = 0; j < 3; j++) {
        const double d = g + (j - 1) * 0.9, reach = 0.028 + 0.016 * b.rng();
        const V3 tip = at + polar(d, reach, 0.018 + 0.02 * b.rng()), axis = polar(d, 0.8, 0.75).normalized();
        b.stem(at, tip, 0.0009, 0.0008, wood, {.cols = 3});
        if (i % 3 == 2 && k < 4) {
          b.bead(tip + axis * 0.0055, 0.0062, 0.0066, Colour("#f2a423"),
                 {.axis = axis, .rows = 5, .cols = 9, .shape = [](double, double x) { return 1 + 0.08 * cos(3 * x); }});
          b.bead(tip + axis * 0.012, 0.0018, 0.0014, wood, {.axis = axis, .rows = 2, .cols = 5});
        } else if (j == 1 && k < 5) {
          b.bead(tip + axis * 0.004, 0.003, 0.0052, accent.lerp(b.base, 0.25), {.axis = axis, .rows = 4, .cols = 6});
        } else {
          const Frame ring(axis);
          const double spin = b.rng() * tau, r = 0.0125;
          for (int e = 0; e < 6; e++) {
            const bool is_big = e % 2 == 0;
            addSheet(b, tip + axis * 0.001, ring(spin + e * tau / 6), r * (is_big ? 1 : 0.5),
                     r * (is_big ? 0.46 : 0.12), is_big ? accent : accent.lerp(amber, 0.3),
                     {.axis = axis, .from = 1.05, .to = 1.35, .widest = 0.62, .narrow = 0.25, .tip = 0.45, .cup = 0.25,
                      .tile = 2, .cols = is_big ? 4 : 2, .rows = is_big ? 5 : 3, .light = {0.97, 1.06}});
          }
          addStamens(b, tip, axis, 3, r * 0.3, r * 0.42, white, {.anther = gold, .width = r * 0.06});
        }
      }
    }
  }
}

// Silver mountain daisy: sword leaves with a satin skin and a felted back.
void semicordata(Brush& b) {
  const Colour accent = lit(b.accent), silver("#dde3d6");
  const auto satin = [&](double, double x, const Colour& c) {
    return c.lerp(silver, 0.12 + (isOdd(4 * (x + 1)) ? 0.26 : 0) + (abs(x) > 0.95 ? 0.5 : 0));
  };
  for (int k = 0; k < 2; k++) {
    const V3 crown = polar(b.phase + (k ? 2.3 : 0), k ? 0.24 : 0);
    const double size = k ? 0.72 : 1;
    const int n = k ? int(rounded(b.count * 0.62)) : b.count;
    for (int i = 0; i < n; i++) {
      const double q = 1 - double(i) / n, a = b.phase + k + i * golden;
      const double length = 0.37 * size * (0.62 + 0.38 * sin(PI * min(1.0, 0.25 + 0.6 * q)) + 0.06 * b.random());
      const double from = 0.1 + 0.92 * pow(q, 1.2) + 0.07 * b.random(), w = b.width * size * (0.75 + 0.3 * q);
      const V3 at = crown + polar(a, 0.03 * q, 0.05 * (1 - q));
      SheetStyle sword{.from = from, .to = from + 0.25 + 0.45 * q, .widest = 0.46, .narrow = 0.72, .tip = 0.86,
                       .cup = 0, .fold = 0.3, .twist = 0.12 * b.random(), .cols = 8, .rows = 9, .light = {0.94, 1.1},
                       .rib = 0, .paint = satin,
                       .relief = [](double, double x) { return isOdd(4 * (x + 1)) ? 0.03 : 0; }};
      addSheet(b, at, a, length, w, b.varied(b.base, 0.14), sword);
      if (i >= n * 0.7) continue;
      sword.cols = 2;
      sword.light = {0.98, 1.08};
      sword.paint = {};
      sword.relief = [](double, double) { return -0.05; };
      addSheet(b, at, a, length, w * 0.98, back, sword);
    }
  }
  for (int i = 0; i < 5; i++) {
    const V3 crown = i > 3 ? polar(b.phase + 2.3, 0.24) : V3{};
    const double a = b.phase + 1.4 + i * golden, h = 0.36 + 0.09 * b.rng();
    const V3 top = crown + polar(a, 0.1 + 0.07 * b.rng(), h);
    const auto path = addPetiole(b, crown + polar(a, 0.02), top, 0.0062, felt,
                                 {.bow = 0.05, .taper = 0.85, .rows = 8, .cols = 7});
    for (int k = 0; k < 8; k++)
      addSheet(b, path(0.22 + 0.09 * k), a + k * golden, 0.06 - 0.003 * k, 0.0055, b.base.lerp(felt, 0.5),
               {.from = 0.15, .to = 0.7, .narrow = 0.8, .tip = 1, .cols = 2, .rows = 4});
    const V3 axis = (polar(a, 0.5, 1) + polar(1.3, 0.35)).normalized();
    addDaisy(b, top + axis * 0.006, axis, 0.043 + 0.006 * b.rng(),
             {.rays = 44, .width = 0.055, .tint = accent, .disc = gold, .heart = Colour("#d98d12"), .size = 0.33,
              .rise = 0.16, .bract = b.base.lerp(felt, 0.6), .florets = 60, .layers = 2});
  }
}

// Golden speargrass: hundreds of straight, needle-tipped blades. Leafy spines and golden flower clusters are stacked up
// the tall column.
void aurea(Brush& b) {
  const Colour accent = lit(b.accent), amber("#dd8a22"), straw("#d9b856");
  const auto addSpear = [&](const V3& at, const V3& d, double length, double w, const Colour& tint, double tipped,
                            const V3& side) {
    const V3 across = side.normalized(), n = across.cross(d).normalized();
    b.patch(4, 2, 1, [&](double u, double t) -> Brush::Dot {
      const double x = 2 * u - 1;
      const double half = w * (0.75 + 0.25 * sin(PI * t)) * (t == 1 ? 0.04 : 1 - 0.45 * pow(t, 3));
      return {at + d * (length * t) + across * (half * x) + n * (half * (0.55 * abs(x)) - 0.03 * length * t * t),
              (tint * (0.78 + 0.32 * t)).lerp(amber, tipped * pow(t, 5) + 0.28 * abs(x) * tipped)};
    });
  };
  for (int i = 0; i < b.count; i++) {
    const double q = (i + 0.5) / b.count, a = b.phase + i * golden;
    const double tilt = 1.53 * pow(q, 0.62) + 0.07 * b.random();
    const V3 d = polar(a, sin(tilt), cos(tilt)), foot = polar(a, 0.05 * sqrt(q), 0.09 * (1 - q) + 0.03);
    const double length = 0.5 * (0.8 + 0.3 * b.rng());
    const Colour fresh = b.varied(b.base, 0.4), tint = fresh.lerp(Colour("#b99a35"), 0.35 * square(b.rng()));
    const V3 side = d.cross(polar(a, 0.2, 1)).normalized();
    const double fork = 0.36 + 0.08 * b.rng();
    addSpear(foot, d, length, b.width, tint, 0.65, side);
    // The leaf is once divided into rigid pairs that point forward.
    for (int k = 0; k < 2; k++)
      for (const int s : {-1, 1})
        addSpear(foot + d * (length * (fork + 0.2 * k)), (d + side * (s * (0.3 - 0.06 * k))).normalized(),
                 length * (0.62 - 0.2 * k) * (0.9 + 0.2 * b.rng()), b.width * 0.85, tint, 0.65,
                 side + d * -side.dot(d));
  }
  for (int i = 0; i < 3; i++) {
    const double a = b.phase + 0.7 + i * tau / 3, h = 1.05 - 0.14 * i, lean = 0.13 + 0.1 * i;
    const auto path = [&](double t) { return polar(a, lean * pow(t, 1.2) + 0.015, 0.05 + h * t); };
    b.sweep(path, [](double t) { return 0.017 * (1 - 0.72 * t); }, accent.lerp(Colour("#e0b24a"), 0.4),
            {.rows = 10, .cols = 8});
    constexpr int nodes = 46;
    for (int k = 0; k < nodes; k++) {
      const double t = 0.33 + 0.66 * k / nodes, g = a + k * golden;
      const double fat = (1 - 0.72 * pow((t - 0.33) / 0.67, 1.6)) * min(1.0, 0.5 + 6 * (t - 0.33));
      const V3 at = path(t), d = polar(g, 1, 0.75 + 0.5 * t).normalized();
      addSpear(at, d, 0.065 + 0.115 * fat, 0.0044, accent.lerp(straw, 0.5 * b.rng()), 0.7, d.cross(upward));
      for (const int s : {-1, 1}) {
        const V3 out = (d + polar(g + PI / 2) * (0.45 * s)).normalized();
        addSpear(at + d * 0.012, out, 0.045 + 0.07 * fat, 0.003, accent.lerp(amber, 0.4), 0.7, out.cross(upward));
      }
      // Small rounded umbels crowd in the axil of every spiny bract.
      for (int j = 0; j < 9; j++) {
        const double w = g + 0.32 * (j - 4), reach = 0.014 + 0.046 * fat * (0.35 + 0.75 * b.rng());
        const V3 c = at + polar(w, reach, 0.024 * b.rng());
        if (j % 4 == 0) addHair(b, line(at, c), 0.0024, accent, {.rows = 1, .taper = 0.2});
        const double r = (0.0052 + 0.0042 * fat) * (0.75 + 0.5 * b.rng());
        const Colour young = accent.lerp(Colour("#f3dfa0"), 0.75 * b.rng());
        b.bead(c, r, r * 0.8, young.lerp(Colour("#7a4a26"), 0.3 * square(b.rng())),
               {.axis = polar(w, 1, 0.6).normalized(), .rows = 3, .cols = 5,
                .paint = [](double y, double, const Colour& tint, const V3&) { return tint * (0.68 + 0.5 * y); }});
      }
    }
  }
}

// Vegetable sheep: one woolly skin over many soft lobes. All lobes belong to one smooth field, and each has its own
// patch so that the tiny rosettes of the relief tile keep their size.
class Fleece {
  static constexpr double wide = 0.52, high = 0.36;
  struct Lobe {
    V3 at;
    double r = 0, height = 0, tone = 0, spin = 0;
  };

 public:
  explicit Fleece(Brush& b) : phase_(b.phase) {
    for (int i = 0; i < b.count; i++) {
      // An even spiral over the dome, spaced by the area of the ellipsoid.
      const double k = (i + 0.5) / b.count, y = 1 - 1.2 * k, flat = sqrt(max(0.0, 1 - y * y));
      const double a = b.rng() * tau;
      const V3 off = polar(a, 0.02 * b.rng());
      Lobe lobe{.at = core((polar(b.phase + i * golden, flat * wide, y * high) + off).normalized())};
      lobe.r = b.width * (0.82 + 0.5 * b.rng());
      lobe.height = 0.031 + 0.024 * b.rng();
      lobe.tone = 0.35 + 0.35 * b.rng();
      lobe.spin = b.rng() * tau;
      lobes_.push_back(lobe);
    }
  }

  // Which way the skin faces at a point of it, before it is lifted by `low`.
  static V3 facing(const V3& p) {
    return V3{p.x / (wide * wide), p.y / (high * high), p.z / (wide * wide)}.normalized();
  }

  struct Spot {
    V3 place;
    double under, tone;  // how far the lobe lies beneath the skin, and how pale the skin is
  };
  // The skin above one lobe, by the distance from its middle.
  class Piece {
   public:
    Piece(const Fleece& fleece, const size_t i)
        : fleece_(fleece), lobe_(fleece.lobes_[i]), ring_(facing(lobe_.at)), x_(ring_(lobe_.spin)),
          z_(ring_(lobe_.spin + PI / 2)) {
      for (const Lobe& other : fleece.lobes_)
        if (other.at.distanceTo(lobe_.at) < 0.26) near_.push_back(&other);
    }
    Spot operator()(double x, double y) const {
      constexpr double soft = 0.0045;
      const V3 p = fleece_.core((lobe_.at + x_ * x + z_ * y).normalized());
      double sum = 0, own = 0, tone = 0;
      for (const Lobe* o : near_) {
        const double e = exp(o->height * (1 - 1.05 * (p - o->at).lengthSq() / (o->r * o->r)) / soft);
        sum += e;
        tone += e * o->tone;
        if (o == &lobe_) own = e;
      }
      const double under = soft * log(sum / own);
      V3 place = p + facing(p) * (soft * log(sum) - 0.3 * under);
      place.y = max(0.0, place.y + low);
      return {place, under, tone / sum};
    }

   private:
    const Fleece& fleece_;
    const Lobe& lobe_;
    Frame ring_;
    V3 x_, z_;
    std::vector<const Lobe*> near_;
  };

  static constexpr double low = 0.07;

 private:
  // An ellipsoid with broad swellings; it bulges a little above the ground.
  V3 core(const V3& d) const {
    const double g = std::atan2(d.z, d.x), flat = d.x * d.x + d.z * d.z, side = square(min(1.0, 1.6 * sqrt(flat)));
    const double swell = 1 + side * (0.05 * sin(3 * g + phase_) + 0.035 * sin(5 * g + 2 * phase_ + 3 * d.y) +
                                     0.03 * sin(7 * d.y + 2 * g));
    return d * (swell / sqrt(flat / (wide * wide) + d.y * d.y / (high * high)));
  }

  double phase_;
  std::vector<Lobe> lobes_;
};

void eximia(Brush& b) {
  const Fleece fleece(b);
  const Colour accent = lit(b.accent), red("#96504f"), rust("#8a5a45"), straw("#d8b878");
  for (int i = 0; i < b.count; i++) {
    const Fleece::Piece piece(fleece, size_t(i));
    constexpr double half = 0.082;
    b.patch(8, 8, 3, [&](double u, double t) -> Brush::Dot {
      const auto [place, under, tone] = piece((2 * u - 1) * half, (2 * t - 1) * half);
      return {place, b.base.lerp(accent, tone) * (1.06 - 0.2 * min(1.0, under / 0.02))};
    });
    // Dull red flower heads sit in loose drifts on a few of the lobes.
    const int heads = i % 11 == 2 ? 16 : i % 7 == 5 ? 3 : 0;
    for (int k = 0; k < heads; k++) {
      const double a = k * golden + i, q = 0.07 * b.rng(), x = q * cos(a) + 0.01 * b.random();
      const auto [at, under, tone] = piece(x, q * sin(a) + 0.01 * b.random());
      if (at.y < 0.04 || under > 0.004) continue;
      const V3 axis = Fleece::facing(at + upward * -Fleece::low);
      const Frame ring(axis);
      const double r = 0.0048;
      b.bead(at, r * 0.75, r * 0.6, k % 3 ? red : rust, {.axis = axis, .rows = 2, .cols = 5});
      for (int j = 0; j < 6; j++)
        addHair(b, [&, place = at](double t) {
          return place + ring(j * golden + k) * (r * (0.2 + 0.85 * t)) + axis * (r * (0.35 + 0.75 * t));
        }, 0.0021, j % 3 ? red : straw, {.rows = 1, .taper = 0.4, .tile = 2});
    }
  }
}

// South Island edelweiss: a mat of tiny silver rosettes under woolly stars.
void grandiceps(Brush& b) {
  const double radius = 0.135;
  const Colour cream = lit(b.accent.lerp(Colour("#fbf6dc"), 0.7));
  // The upright inner leaves show their shaded backs, so they start out cooler.
  const Colour cool = b.base.lerp(Colour("#9cc4e2") * 1.2, 0.46);
  const auto ground = [&](double a, double q) {
    return 0.013 * (1 - pow(q, 3)) + 0.003 * sin(5 * q * cos(a) + b.phase) * (1 - q);
  };
  // Old shoots and shade fill the gaps below the rosettes.
  const Colour old = b.base.lerp(Colour("#8d8f7c"), 0.4);
  b.patch(4, 22, 3, [&](double u, double t) -> Brush::Dot {
    const double a = u * tau, q = 1 - t;
    return {polar(a, radius * q * (1 + 0.05 * sin(3 * a + b.phase)), ground(a, q)), old * (0.62 + 0.1 * t)};
  }, true);
  const auto addLeaf = [&](const V3& at, const V3& axis, const V3& d, double length, double tilt, const Colour& tint) {
    addSheet(b, at, d, length, length * 0.36, tint,
             {.axis = axis, .from = tilt, .to = tilt + 0.42, .widest = 0.6, .narrow = 0.62, .tip = 0.42, .cup = 0.3,
              .cols = 2, .rows = 3, .light = {0.78, 1.1}, .rib = 0});
  };
  for (int i = 0; i < b.count; i++) {
    const double q = sqrt((i + 0.4) / b.count), a = b.phase + i * golden;
    const V3 at = polar(a + 0.04 * b.random(), radius * q, ground(a, q) - 0.001);
    const V3 axis = polar(a, 0.6 * q * q + 0.12 * b.random(), 1).normalized();
    const Frame ring(axis);
    const double size = b.width * (0.75 + 0.45 * b.rng());
    const Colour tint = b.varied(b.base, 0.22);
    const double high = size * (0.35 + 0.4 * b.rng());
    for (int k = 0; k < 11; k++) {
      const double t = k / 10.0;
      addLeaf(at + axis * (high * t), axis, ring(k * golden + i), size * (1 - 0.5 * t), 1.3 - 1.1 * t,
              tint.lerp(cool, t));
    }
  }
  const Colour dark("#a5761c");
  for (int i = 0; i < 15; i++) {
    const double a = b.phase + 0.5 + i * golden, q = sqrt((i + 0.4) / 15), h = 0.026 + 0.016 * b.rng();
    const V3 top = polar(a, radius * 0.98 * q, h + ground(a, q));
    const auto path = addPetiole(b, polar(a, radius * 0.88 * q, 0.004), top, 0.0021, b.base.lerp(back, 0.4),
                                 {.bow = 0.05, .taper = 0.95, .rows = 4, .cols = 5});
    const V3 axis = (polar(a, 0.5 * q, 1) + polar(1.3, 0.3)).normalized();
    const Frame ring(axis);
    const double r = 0.0165 * (0.85 + 0.3 * b.rng());
    const int n = 7 + int(4 * b.rng());
    for (int k = 0; k < 9; k++)
      addLeaf(path(0.25 + 0.08 * k), upward, polar(k * golden + i), 0.0085, 0.75, b.base.lerp(back, 0.25));
    // Thick felted bracts: a rounded section, a blunt end and uneven lengths.
    for (int k = 0; k < n; k++) {
      const double g = k * tau / n + 0.22 * b.random();
      const V3 d = (ring(g) + axis * (0.08 + 0.2 * b.random())).normalized();
      const double length = r * (0.55 + 0.45 * b.rng()), w = r * (0.25 + 0.05 * b.rng());
      addPulp(b, top + ring(g) * (r * 0.22), d, length, w, r * 0.25, cream,
              {.face = axis,
               .shape = [](double t) { return (0.84 + 0.24 * t) * sqrt(max(0.0, 1 - pow(t, 6))); }, .neck = 0.85,
               .bend = -0.12, .keel = 0, .rows = 6, .cols = 8, .tile = 2,
               .paint = [](double t, double, const Colour& c, double) { return c * (0.98 + 0.05 * t); }});
    }
    // Separate small flower heads, each a cushion of its own.
    const int heads = 9 + int(4 * b.rng());
    b.bead(top + axis * (r * 0.02), r * 0.44, r * 0.12, dark.lerp(cream, 0.3), {.axis = axis, .rows = 4, .cols = 9});
    for (int k = 0; k < heads; k++) {
      const double s = sqrt((k + 0.3) / heads), size = r * (0.115 + 0.02 * b.rng());
      const V3 out = ring(k * golden), c = top + out * (r * 0.42 * s) + axis * (r * (0.24 - 0.12 * s * s));
      const V3 lean = (axis + out * (0.5 * s)).normalized();
      const Frame rim(lean);
      b.bead(c, size, size * 0.9, b.varied(Colour("#f0b51e"), 0.35),
             {.axis = lean, .rows = 4, .cols = 7,
              .paint = [&](double t, double, const Colour& tint, const V3&) {
                return dark.lerp(tint, clamp(2.4 * t - 0.5));
              }});
      for (int j = 0; j < 9; j++) {
        const V3 d = (rim(j * golden + k) * (0.95 * sqrt((j + 0.3) / 9)) + lean).normalized();
        addHair(b, [&](double t) { return c + d * (size * (0.8 + 0.55 * t)); }, size * 0.42,
                Colour(j % 3 ? "#ffd23a" : "#e9a41c"), {.rows = 1, .taper = 0.2, .tile = 2});
      }
    }
  }
}

// Kakaha: long keeled leaves with silver ribs arch out of a woolly crown.
void fragrans(Brush& b) {
  constexpr int rows = 15;
  const Colour ripe = lit(b.accent), unripe("#3f5a2a"), silver("#d5dcc4"), under = Colour("#b2dcc4") * 1.3;
  for (int i = 0; i < b.count; i++) {
    const double q = (i + 0.5) / b.count, a = b.phase + i * golden;
    const double length = 2.05 * (0.7 + 0.32 * b.rng()) * (1 - 0.2 * square(1 - q));
    const double from = 0.03 + 0.4 * q + 0.05 * b.random();
    // Leaves rise steeply first, and the weight of the blade bends the outer half.
    const double bend = 1.3 + 1.05 * b.rng() * (0.6 + 0.4 * q), sway = 0.35 * b.random();
    const V3 out = polar(a), across = polar(a + PI / 2);
    std::array<V3, rows + 1> mid;
    std::array<double, rows + 1> tilt;
    double x = 0, y = 0;
    for (size_t k = 0; k <= rows; k++) {
      const double s = double(k) / rows, g = from + bend * pow(s, 1.9);
      mid[k] = polar(a, 0.085 * sqrt(q) + x, y) + across * (0.12 * sway * length * s * s);
      tilt[k] = g;
      x += sin(g) * length / rows;
      y += cos(g) * length / rows;
    }
    const double w = b.width * (0.8 + 0.3 * b.rng());
    const Colour tint = b.varied(b.base, 0.2);
    // The green face, then the silver one just beneath it.
    for (const bool is_below : {false, true})
      b.patch(rows, 6, 1, [&](double u, double t, int j, int k) -> Brush::Dot {
        const double s = 2 * u - 1, roll = sway * t * t, g = tilt[size_t(j)];
        const double half = w * min(1.0, 0.7 + 2.4 * t) * pow(1 - pow(max(0.0, (t - 0.35) / 0.65), 1.9), 0.9) + 0.0006;
        const bool is_rib = k == 1 || k == 5;
        const double lift = half * (0.45 * abs(s) + (is_rib ? 0.09 : 0)) - (is_below ? 0.0022 : 0);
        Colour c = (is_below ? under : tint) * (0.84 + 0.24 * sqrt(t));
        // A deep keel with a raised, pale rib on either side of it.
        if (!is_below)
          c = c.lerp(silver, (k == 3 ? 0.3 : is_rib ? 0.4 : 0.05) * (1 - 0.35 * t) + 0.55 * max(0.0, 1 - 7 * t));
        return {mid[size_t(j)] + across * (half * s * cos(roll)) + out * (-lift * cos(g)) +
                    upward * (lift * sin(g) + half * s * sin(roll)),
                c};
      });
  }
  for (int i = 0; i < 4; i++) {
    const double a = b.phase + 0.4 + i * tau / 4;
    const auto path = addPetiole(b, polar(a, 0.05), polar(a, 0.44, 0.74), 0.013, b.base.lerp(silver, 0.5),
                                 {.bow = 0.05, .rows = 7, .cols = 7});
    for (int k = 0; k < 9; k++) {
      const double reach = 0.21 - 0.012 * k;
      const V3 at = path(0.5 + 0.06 * k), end = at + polar(a + k * golden, reach * 0.75, reach * 0.75);
      b.stem(at, end, 0.0034, 0.0022, b.base.lerp(silver, 0.35), {.cols = 5});
      for (int j = 0; j < 17; j++) {
        const V3 d = polar(j * golden, 1, 0.4).normalized();
        b.bead(at.lerp(end, 0.16 + 0.86 * j / 17) + d * 0.0125, 0.0095, 0.0098,
               (j * 7 + k * 3) % 10 < 7 ? b.varied(ripe, 0.3) : unripe, {.axis = d, .rows = 4, .cols = 6});
      }
    }
  }
}

// Snow gentian: one dark stem and a rounded head of white, green-hearted cups.
void corymbifera(Brush& b) {
  const Colour accent = lit(b.accent), bronze("#9a5a34"), dark("#4e2b2c"), green("#c4d768");
  const auto leafTint = [&](double t, double x, const Colour& c) {
    return c.lerp(bronze, 0.12 + 0.35 * pow(abs(x), 4) + 0.45 * pow(t, 4));
  };
  for (int i = 0; i < b.count; i++) {
    const double q = 1 - double(i) / b.count, a = b.phase + i * golden, length = 0.085 * (0.75 + 0.35 * b.rng());
    addSheet(b, polar(a, 0.006, 0.012 * (1 - q)), a, length, 0.0105, b.base,
             {.from = 0.45 + 0.55 * q, .to = 1.45 + 0.35 * q, .widest = 0.62, .narrow = 0.42, .tip = 0.72, .cup = 0,
              .fold = 0.3, .twist = 0.2 * b.random(), .rows = 8, .paint = leafTint});
  }
  const auto path = [&](double t) { return polar(b.phase, 0.008 * sin(3 * t), 0.005 + 0.2 * t); };
  b.sweep(path, [](double t) { return 0.0046 - 0.001 * t; }, dark, {.rows = 8, .cols = 8});
  for (int k = 0; k < 5; k++)
    for (const double s : {0.0, PI}) {
      const double length = 0.058 - 0.005 * k;
      addSheet(b, path(0.2 + 0.185 * k), b.phase + k * 1.57 + s, length, length * 0.14, b.base,
               {.from = 0.35, .to = 1.15, .widest = 0.4, .narrow = 0.75, .tip = 0.85, .cup = 0, .fold = 0.34,
                .rows = 6, .paint = leafTint});
    }
  constexpr int n = 54;
  const V3 hub = path(0.93);
  for (int k = 0; k < n; k++) {
    // Branches rise from the upper leaf pairs and end on one broad dome.
    const double q = sqrt((k + 0.3) / n), a = b.phase + k * golden;
    const V3 at = polar(a, 0.06 * q * 1.02, 0.262 - 0.075 * pow(q, 2.4) + 0.01 * b.random());
    const V3 from = hub + polar(a, 0.003, -0.05 * q - 0.004);
    const V3 joint = at + polar(a, 0.35 * q, 1).normalized() * -0.017;
    if (k % 2 == 0) b.stem(from, joint, 0.0016, 0.0011, dark.lerp(b.base, 0.4), {.cols = 4});
    else addHair(b, line(from, joint), 0.0024, dark.lerp(b.base, 0.55), {.rows = 1, .taper = 0.3});
    const V3 axis = (polar(a + 0.25 * b.random(), 0.95 * q, 1) + polar(1.3, 0.24)).normalized();
    const Frame ring(axis);
    // The calyx keeps every cup on its stalk.
    b.sweep([&](double t) { return joint + axis * (0.009 * t); }, [](double t) { return 0.0013 + 0.0032 * t; },
            b.base.lerp(bronze, 0.3), {.rows = 2, .cols = 6});
    for (int j = 0; j < 5; j++)
      addSheet(b, joint + axis * 0.005, ring(j * tau / 5 + k), 0.011, 0.0021, b.base.lerp(bronze, 0.25),
               {.axis = axis, .from = 0.35, .to = 0.5, .tip = 1, .tile = 0, .cols = 2, .rows = 3});
    const V3 cup = joint + axis * 0.006;
    if (k % 9 == 7) {
      b.bead(cup + axis * 0.007, 0.0042, 0.0095, accent,
             {.axis = axis, .rows = 5, .cols = 8, .tile = 2,
              .shape = [](double, double x) { return 1 + 0.08 * cos(5 * x); }});
      continue;
    }
    const double spin = b.rng() * tau, r = 0.0152 + 0.002 * b.rng();
    for (int j = 0; j < 5; j++)
      addSheet(b, cup, ring(spin + j * tau / 5), r * 1.3, r * 0.5, accent,
               {.axis = axis, .from = 0.3, .to = 1.28 + 0.16 * b.random(), .widest = 0.66, .narrow = 0.4, .tip = 0.44,
                .cup = 0.3, .tile = 2, .rows = 6, .light = {0.96, 1.05},
                .paint = [&](double t, double x, const Colour& c) {
                  return rimmed(t, x, c).lerp(green, 0.85 * max(0.0, 1 - 1.9 * t));
                }});
    b.stem(cup, cup + axis * (r * 0.85), 0.0014, 0.0011, green, {.cols = 5});
    for (int j = 0; j < 5; j++) {
      const V3 tip = cup + axis * (r * 0.88) + ring(spin + (j + 0.5) * tau / 5) * (r * 0.36);
      addHair(b, line(cup + axis * (r * 0.2), tip), 0.0008, green, {.rows = 1, .taper = 0});
      addHair(b, [&](double t) { return tip + axis * (0.0022 * (t - 0.4)); }, 0.0014, Colour("#57504a"),
              {.rows = 1, .taper = 0.2});
    }
  }
}

// Campbell Island daisy: huge corrugated leaves pressed to the ground.
void speciosum(Brush& b) {
  constexpr int ribs = 15;
  const Colour accent = lit(b.accent), pale = b.base.lerp(felt, 0.4);
  const auto crest = [](double x) { return abs(sin(ribs * PI * (x + 1) / 2)); };
  for (int i = 0; i < b.count; i++) {
    const double q = 1 - double(i) / b.count, a = b.phase + i * golden, from = 0.42 + 0.92 * pow(q, 0.6);
    const double length = b.width * (0.38 + 0.66 * pow(q, 0.7)) * (0.94 + 0.12 * b.rng());
    addSheet(b, polar(a, 0.02, 0.035 + 0.05 * (1 - q)), a, length, length * 0.4, b.base,
             {.from = from, .to = from + 0.3 + 0.1 * b.random(), .widest = 0.62, .narrow = 0.3, .tip = 0.5,
              .cup = 0.05, .fold = 0.1, .wave = 0.09, .waves = 1.5, .cols = ribs * 4, .rows = 13,
              .light = {0.9, 1.06}, .rib = 0,
              .paint = [&](double t, double x, const Colour& c) {
                return c.lerp(pale, 0.16 * crest(x) + (abs(x) > 0.96 || t == 1 ? 0.3 : 0)) * (0.7 + 0.4 * crest(x));
              },
              .relief = [&](double t, double x) {
                return 0.05 * crest(x) * pow(sin(PI * min(1.0, t + 0.03)), 0.4);
              }});
  }
  for (int i = 0; i < 6; i++) {
    const double a = b.phase + 0.9 + i * golden, h = 0.31 + 0.1 * b.rng();
    const auto path = addPetiole(b, polar(a, 0.03, 0.04), polar(a, 0.1 + 0.14 * sqrt(i / 6.0), h), 0.0095, pale,
                                 {.bow = 0.05, .taper = 0.7, .rows = 8, .cols = 7});
    for (int k = 0; k < 4; k++)
      addSheet(b, path(0.25 + 0.13 * k), a + k * golden, 0.1 - 0.012 * k, 0.017, b.base.lerp(pale, 0.4),
               {.from = 0.3, .to = 1.1, .tip = 0.8, .rows = 6});
    constexpr int n = 11;
    for (int k = 0; k < n; k++) {
      const double g = a + k * golden, reach = k == n - 1 ? 0.004 : 0.055 - 0.028 * (double(k) / n);
      const V3 at = path(0.7 + 0.3 * k / (n - 1)), end = at + polar(g, reach, 0.02 + 0.55 * reach);
      b.stem(at, end, 0.0032, 0.0028, pale, {.cols = 5});
      addSheet(b, at, g, 0.05, 0.007, b.base.lerp(pale, 0.5),
               {.from = 0.6, .to = 1.3, .tip = 0.9, .cols = 2, .rows = 4});
      const V3 axis = polar(g, 1.1 * (1 - double(k) / n) + 0.1, 0.75).normalized();
      const double r = 0.027 + 0.004 * b.rng();
      addDaisy(b, end + axis * 0.005, axis, r,
               {.rays = 26, .width = 0.085, .tint = accent.lerp(Colour("#e3b9ea"), 0.45 * b.rng()),
                .disc = Colour("#7a2a58"), .heart = Colour("#4a1838"), .size = 0.34, .dome = 0.13, .rise = 0.2,
                .bract = pale, .florets = 22, .rows = 2});
    }
  }
}

// Ross lily: dark recurved straps and stout golden cylinders.
void rossii(Brush& b) {
  constexpr int crowns = 4;
  const Colour accent = lit(b.accent), stalk = b.base.lerp(Colour("#a9c45c"), 0.45);
  const auto crown = [&](int i) { return polar(b.phase + i % crowns * golden, i % crowns ? 0.12 : 0); };
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + i % crowns + i / crowns * golden, q = 1 - double(i) / b.count;
    const double from = 0.22 + 0.62 * q + 0.08 * b.random(), length = 0.43 * (0.75 + 0.35 * b.rng());
    const double w = b.width * (0.85 + 0.3 * b.rng()), to = from + 1.15 + 0.65 * b.rng() + 0.3 * (1 - q);
    addSheet(b, crown(i) + polar(a) * 0.018, a, length, w, b.base,
             {.from = from, .to = to, .widest = 0.2, .narrow = 0.95, .tip = 1, .cup = 0, .fold = 0.42,
              .twist = 0.3 * b.random(), .cols = 6, .rows = 12, .light = {0.84, 1.08}, .rib = 0.2});
  }
  for (int i = 0; i < 10; i++) {
    const double a = b.phase + 0.5 + i * golden, h = 0.25 + 0.1 * b.rng();
    const V3 from = crown(i) + polar(a, 0.015), top = crown(i) + polar(a, 0.06 + 0.1 * b.rng(), h);
    const V3 axis = (top - from).normalized();
    const Frame ring(axis);
    addPetiole(b, from, top, 0.0085, stalk, {.bow = 0.01, .taper = 0.9, .rows = 5, .cols = 8});
    const double length = 0.085 + 0.045 * b.rng(), radius = 0.026 + 0.005 * b.rng();
    b.sweep([&](double t) { return top + axis * (length * t); },
            [&](double t) { return radius * 0.72 * sqrt(max(0.02, 1 - pow(t, 4))); }, accent * 0.62,
            {.rows = 7, .cols = 9});
    constexpr int n = 170;
    for (int k = 0; k < n; k++) {
      const double t = (k + 0.5) / n, w = min(1.0, 0.6 + 5 * t) * sqrt(max(0.0, 1 - pow(t, 3.4)));
      const V3 out = ring(k * golden), d = (out + axis * (0.15 + 1.7 * pow(t, 7))).normalized();
      const V3 at = top + axis * (length * t) + out * (radius * 0.7 * w);
      const Colour ripe = accent.lerp(Colour("#ffd32e"), 0.7 * b.rng()), tint = ripe * (0.92 + 0.2 * b.rng());
      if (t > 0.86) {
        b.bead(at + d * 0.003, 0.0027, 0.0042, tint.lerp(Colour("#b8b534"), 0.5),
               {.axis = d, .rows = 3, .cols = 5, .tile = 2});
        continue;
      }
      // Six-pointed stars with the stamens standing clear of the tepals.
      const Frame face(d);
      const V3 tip = at + d * (0.004 + 0.004 * w);
      b.patch(1, 12, 2, [&](double u, double, int j, int q) -> Brush::Dot {
        const V3 ray = face(u * tau + k);
        if (!j) return {at + ray * 0.0006, accent * 0.55};
        return {tip + ray * (q % 2 ? 0.0034 : 0.0082) + d * (q % 2 ? 0 : 0.0022), tint * (q % 2 ? 0.8 : 1.12)};
      }, true);
      for (int j = 0; j < 3; j++)
        addHair(b, [&](double s) { return at + d * (0.003 + 0.0105 * s) + face(j * 2.1 + k) * (0.0045 * s); }, 0.0017,
                Colour("#ffdc3c"), {.rows = 1, .taper = 0, .tile = 2});
    }
  }
}

// Mountain foxglove: scalloped, quilted leaves and tiers of white flowers.
void macrophylla(Brush& b) {
  const Colour accent = lit(b.accent), stalk = b.base.lerp(Colour("#a8a25c"), 0.45), lemon("#f3d64a");
  const auto quilt = [](double t, double x) { return sin(PI * (t * 9 - 2.2 * abs(x))); };
  const auto addScallop = [&](const V3& at, double a, double length, double from, double to, double wide = 0.44) {
    addSheet(b, at, a, length, length * wide, b.base,
             {.from = from, .to = to, .widest = 0.5, .narrow = 0.45, .tip = 0.5, .cup = 0.08, .fold = 0.14,
              .back = 0.05, .wave = 0.02, .tooth = 0.08, .bite = 6, .cols = 8, .rows = 18, .rib = 0.12,
              .paint = [&](double t, double x, const Colour& c) { return c * (0.94 + 0.16 * quilt(t, x)); },
              .relief = [&](double t, double x) {
                return 0.045 * quilt(t, x) * sqrt(1 - abs(x)) * min(1.0, 4 * abs(x) + 0.2);
              }});
  };
  for (int i = 0; i < b.count; i++) {
    const double q = sqrt((i + 0.4) / b.count), a = b.phase + i * golden, length = b.width * (0.72 + 0.45 * b.rng());
    const V3 at = polar(a, 0.035 + 0.115 * q, 0.055 - 0.035 * q + 0.022 * b.rng());
    addPetiole(b, polar(a, 0.02 + 0.03 * q), at, 0.0021, stalk, {.rows = 4, .cols = 5});
    const double from = 0.75 + 0.45 * q + 0.15 * b.random();
    addScallop(at, a + 0.5 * b.random(), length, from, from + 0.5);
  }
  for (int i = 0; i < 4; i++) {
    const double a = b.phase + 0.7 + i * golden, h = 0.3 - 0.034 * i;
    const V3 foot = polar(a, 0.03 + 0.03 * sqrt(double(i)));
    const auto path = [&](double t) { return foot + polar(a + 0.6 * t, 0.045 * t, h * t); };
    b.sweep(path, [](double t) { return 0.0025 - 0.0008 * t; }, stalk, {.rows = 9, .cols = 6});
    for (int k = 0; k < 3; k++) {
      const V3 at = path(min(1.0, 0.42 + 0.27 * k + 0.04));
      const int n = k == 2 ? 5 : 4;
      for (int j = 0; j < 3; j++) addScallop(at, a + k + j * tau / 3, 0.036 - 0.009 * k, 1, 1.6, 0.36);
      if (!k && i % 2) continue;
      for (int j = 0; j < n; j++) {
        const double g = a + 0.5 + k + j * tau / n + 0.3 * b.random(), reach = 0.03 + 0.012 * b.rng();
        const V3 end = at + polar(g, reach, 0.034 + 0.014 * b.rng());
        addPetiole(b, at, end, 0.0009, stalk, {.taper = 0.9, .rows = 4, .cols = 4});
        const V3 axis = polar(g, 1, 0.12 + 0.35 * b.rng()).normalized();
        const Frame ring(axis);
        for (int e = 0; e < 5; e++)
          addSheet(b, end, ring(e * tau / 5), 0.0075, 0.0017, stalk,
                   {.axis = axis, .from = 0.25, .to = 0.45, .tip = 0.8, .tile = 0, .cols = 2, .rows = 3});
        if (k == 2 && j == n - 1) {
          b.bead(end + axis * 0.004, 0.0032, 0.0048, accent.lerp(stalk, 0.35), {.axis = axis, .rows = 4, .cols = 6});
          continue;
        }
        // A short tube opens into five broad lobes, the lower three longest.
        const double r = 0.0135 + 0.0015 * b.rng();
        b.sweep([&](double s) { return end + axis * (0.0068 * s); }, [](double s) { return 0.0014 + 0.0018 * s; },
                accent.lerp(lemon, 0.2), {.rows = 2, .cols = 8, .tile = 2});
        const V3 mouth = end + axis * 0.0062, down = -(upward + axis * -upward.dot(axis)).normalized();
        const V3 side = down.cross(axis);
        for (int e = 0; e < 5; e++) {
          const double turn = e * tau / 5;
          const V3 d = down * cos(turn) + side * sin(turn);
          const bool is_low = cos(turn) > 0;
          addSheet(b, mouth + d * 0.0016, d, r * (is_low ? 1 : 0.82), r * 0.42, accent,
                   {.axis = axis, .from = 0.85, .to = 1.5, .widest = 0.68, .narrow = 0.42, .tip = 0.36, .cup = 0.15,
                    .tile = 2, .rows = 5, .light = {0.98, 1.06},
                    .paint = [&](double s, double x, const Colour& c) {
                      return rimmed(s, x, c).lerp(lemon, max(0.0, (is_low ? 0.9 : 0.55) - 2.4 * s));
                    }});
        }
        b.bead(mouth + axis * 0.0006, 0.0026, 0.0012, Colour("#c7a92e"), {.axis = axis, .rows = 2, .cols = 6});
        addStamens(b, mouth, axis, 4, 0.0022, 0.0042, lemon, {.anther = Colour("#e0b23a"), .width = 0.0005});
      }
    }
  }
}

// New Zealand harebell: flat tufts of spoon leaves and one pale bell a stem.
void albomarginata(Brush& b) {
  constexpr int tufts = 6;
  const Colour accent = lit(b.accent), wine("#8d5a3c");
  const auto tuft = [&](int i) { return polar(b.phase + i * golden, 0.052 * sqrt(double(i))); };
  for (int i = 0; i < tufts; i++)
    for (int k = 0; k < b.count; k++) {
      const double q = 1 - double(k) / b.count, a = i + k * golden, length = 0.026 * (0.72 + 0.45 * b.rng());
      addSheet(b, tuft(i) + polar(a) * 0.002, a, length, length * 0.17, b.base,
               {.from = 0.55 + 0.6 * q, .to = 1.3 + 0.35 * q, .widest = 0.7, .narrow = 0.32, .tip = 0.55, .cup = 0.25,
                .rows = 6, .paint = [](double t, double x, const Colour& c) {
                  return c.lerp(felt, abs(x) > 0.9 && t > 0.3 ? 0.5 : 0);
                }});
    }
  for (int i = 0; i < 15; i++) {
    const V3 foot = tuft(i % tufts);
    const double a = b.phase + 0.4 + i * golden, h = 0.105 + 0.055 * b.rng();
    const bool is_nodding = i % 5 == 4;
    const auto path = [&](double t) {
      return foot + polar(a, 0.035 * t * t + 0.004, h * t - (is_nodding ? 0.014 * max(0.0, t - 0.86) * 7 : 0));
    };
    b.sweep(path, [](double t) { return 0.0007 - 0.0002 * t; }, b.base.lerp(wine, 0.55), {.rows = 9, .cols = 4});
    for (int k = 0; k < 3; k++)
      addSheet(b, path(0.1 + 0.11 * k), a + k * golden, 0.013, 0.0015, b.base,
               {.from = 0.3, .to = 1, .tip = 0.9, .cols = 2, .rows = 4});
    const V3 top = path(1);
    const V3 axis = (is_nodding ? polar(a, 0.7, -0.8) : polar(a, 0.65, 0.8) + polar(1.3, 0.3)).normalized();
    const Frame ring(axis);
    b.bead(top + axis * 0.0015, 0.0018, 0.0032, b.base.lerp(wine, 0.3),
           {.axis = axis, .rows = 4, .cols = 7, .tile = 0});
    for (int k = 0; k < 5; k++)
      addSheet(b, top + axis * 0.0035, ring(k * tau / 5), 0.0048, 0.0008, b.base,
               {.axis = axis, .from = 0.4, .to = 0.7, .tip = 1, .tile = 0, .cols = 2, .rows = 2});
    if (i % 7 == 6) {
      b.bead(top + axis * 0.007, 0.0022, 0.005, accent, {.axis = axis, .rows = 4, .cols = 7, .tile = 2});
      continue;
    }
    const double r = 0.0145 + 0.002 * b.rng();
    const Colour hue = accent.lerp(white, 0.5 * b.rng());
    addLimb(b, top + axis * 0.0035, axis, r * (is_nodding ? 0.8 : 1),
            {.cut = 0.68, .blunt = 0.72, .depth = is_nodding ? 1.1 : 0.52, .curl = is_nodding ? 0 : 0.34, .rows = 7,
             .seg = 6, .throat = Colour("#eef0c8"), .mid = hue, .rim = hue.lerp(white, 0.35),
             .vein = Colour("#8f9be0"), .tube = 0.13, .bell = 0.95});
    b.stem(top + axis * 0.003, top + axis * 0.0095, 0.0006, 0.0008, white, {.cols = 4});
    for (int k = 0; k < 3; k++)
      addHair(b, [&](double t) { return top + axis * (0.0093 + 0.0012 * t) + ring(k * 2.1) * (0.002 * t); }, 0.0011,
              Colour("#f4eec0"), {.rows = 1, .taper = 0.2, .tile = 2});
  }
}

// Woodrose: a leafless parasite. Scaly buds break the soil above a warty tuber and open around a crowd of pale flower
// spikes.
void taylorii(Brush& b) {
  const Colour accent = lit(b.accent), dark("#3b211d"), cream("#e9d6b4"), pink("#c98d86");
  // The warty tuber swells just above the soil.
  for (int i = 0; i < 6; i++) {
    const double r = 0.034 + 0.016 * b.rng(), high = 0.013 + 0.007 * b.rng();
    const V3 at = polar(b.phase + i * golden, 0.062 * sqrt(i / 5.0));
    const Colour tint = Colour("#4b362a").lerp(b.base, 0.2 * b.rng());
    b.patch(6, 18, 3, [&](double u, double t) -> Brush::Dot {
      const double g = u * tau, wart = sin(5 * g + i + 9 * t) * sin(7 * t * PI + 3 * g);
      return {at + polar(g, r * t * (1 + 0.07 * sin(3 * g + i))) +
                  upward * (high * sqrt(max(0.0, 1 - pow(t, 2.4))) * (1 + 0.16 * wart)),
              tint * (1 - 0.3 * t + 0.3 * wart)};
    }, true);
  }
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + i * golden, q = sqrt((i + 0.15) / b.count);
    const double size = b.width * (0.72 + 0.5 * b.rng()) * (1.1 - 0.25 * q);
    const double open = i % 3 == 0 ? 0 : i % 3 == 1 ? 0.55 : 1, h = size * 2.1, wide = size * (0.78 + 0.28 * open);
    const V3 at = polar(a, 0.1 * q, 0.006), axis = polar(a, 0.5 * q, 1).normalized();
    const Frame ring(axis);
    // A short stock and a full body sit inside the overlapping scales.
    b.bead(at + axis * (h * 0.36), wide * 0.72, h * 0.42, b.base.lerp(dark, 0.45),
           {.axis = axis, .rows = 6, .cols = 10, .tile = 0});
    constexpr int tiers = 4, per = 8;
    for (int k = 0; k < tiers * per; k++) {
      const int tier = k / per;
      const double g = (k % per + 0.5 * (tier % 2)) * (tau / per) + 0.12 * b.random(), f = tier / (tiers - 1.0);
      const V3 out = ring(g), root = at + axis * (h * (0.02 + 0.13 * tier)) + out * (wide * (0.5 + 0.1 * sin(PI * f)));
      const double lean = 0.42 - 0.12 * f;
      const Colour ground = b.base.lerp(accent, 0.12 + 0.75 * f * b.rng() + 0.15 * f), tint = b.varied(ground, 0.5);
      const double length = h * (0.42 + 0.26 * f) * (0.9 + 0.2 * b.rng());
      const double to = open > 0 ? lean - 0.35 + 0.95 * open * (0.5 + 0.5 * b.rng()) : -0.72 - 0.2 * f;
      addSheet(b, root, out, length, wide * 0.34, tint,
               {.axis = axis, .from = lean + 0.12 * open, .to = to, .widest = 0.42, .narrow = 0.75, .tip = 0.72,
                .cup = -0.35, .twist = 0.3 * b.random() * open, .tile = 0, .rows = 7, .light = {0.8, 1.1},
                // Dark veins and brown tips over the pink to straw ground.
                .paint = [&](double t, double x, const Colour& c) {
                  const double line = abs(x) < 0.05 ? 0.62 : abs(x) > 0.95 ? 0.4 : 0.06;
                  return c.lerp(cream, 0.6 * max(0.0, 1 - 2 * t)).lerp(dark, line * min(1.0, 2 * t) + 0.5 * pow(t, 4));
                }});
    }
    if (open == 0) continue;
    constexpr int spikes = 17;
    for (int k = 0; k < spikes; k++) {
      const double s = sqrt((k + 0.4) / spikes);
      const V3 out = ring(k * golden), foot = at + axis * (h * 0.55) + out * (wide * 0.5 * s);
      const V3 d = (axis + out * (0.35 * s)).normalized();
      const double length = h * (0.17 + 0.05 * b.rng()) * (1 - 0.25 * s);
      b.bead(foot + d * length, wide * 0.13, length, cream.lerp(pink, 0.65 * b.rng()),
             {.axis = d, .rows = 7, .cols = 7,
              .shape = [](double z, double x) { return 1 + 0.2 * sin(4 * x + 13 * z); },
              .paint = [](double t, double x, const Colour& c, const V3&) {
                return c * (0.72 + 0.36 * (0.5 + 0.5 * sin(5 * x + 25 * t)) + 0.1 * t);
              }});
    }
  }
}

// Marlborough rock daisy: broad leather leaves in rosettes at the shoot ends make a low mound. The felt shows below,
// along the rim and on the buds.
void insignis(Brush& b) {
  const Colour accent = lit(b.accent), wool = back.lerp(Colour("#c9bfa6"), 0.35), wood("#8a7a66");
  const auto addLeather = [&](const V3& at, const V3& axis, const V3& d, double length, double tilt) {
    // A leaf that would dip into the soil is held higher.
    for (int k = 0; k < 8; k++)
      if (at.y + (length + 0.02) * (sin(tilt + 0.2) * d.y + cos(tilt + 0.2) * axis.y) < 0.012) tilt -= 0.12;
    const Colour hue = b.base.lerp(Colour("#7c8f45"), 0.35 * b.rng()), tint = b.varied(hue, 0.22);
    const double w = length * (0.3 + 0.035 * b.rng());
    SheetStyle leaf{.axis = axis, .from = tilt, .to = tilt + 0.3, .widest = 0.56, .narrow = 0.3, .tip = 0.5,
                    .cup = 0.05, .fold = 0.05, .twist = 0.22 * b.random(), .rows = 7, .light = {0.9, 1.06}, .rib = 0,
                    .paint = [](double t, double x, const Colour& c) {
                      return c.lerp(felt, abs(x) < 0.05 ? 0.3 * (1 - 0.8 * t) : 0);
                    }};
    const V3 foot = at + d * (0.022 * sin(tilt)) + axis * (0.022 * cos(tilt));
    b.stem(at, foot, 0.0034, 0.003, wool, {.cols = 5});
    addSheet(b, foot, d, length, w, tint, leaf);
    // The felted underside is a little wider, which leaves a thin white margin.
    leaf.light = {0.96, 1.06};
    leaf.paint = {};
    leaf.relief = [](double, double) { return -0.045; };
    addSheet(b, foot, d, length * 1.02, w * 1.045, back, leaf);
  };
  for (int i = 0; i < b.count; i++) {
    const double q = pow((i + 0.3) / b.count, 0.4), a = b.phase + i * golden;
    const V3 end = polar(a, 0.4 * q, 0.05 + 0.3 * (1 - pow(q, 3)) + 0.03 * b.random()), foot = polar(a, 0.05 * q);
    b.sweep([&](double t) {
      return foot.lerp(end, t) + polar(a) * (0.06 * q * sin(PI * t)) + upward * (0.02 * sin(PI * t));
    }, [](double t) { return 0.0075 - 0.003 * t; }, wood,
            {.rows = 6, .cols = 6, .paint = [&](double t, double, const Colour& c, const V3&) {
              return c.lerp(wool, clamp(3 * t - 1.8));
            }});
    const V3 axis = polar(a, 1.25 * pow(q, 1.6), 1).normalized();
    const Frame ring(axis);
    const double spin = b.rng() * tau;
    for (int k = 0; k < 8; k++) {
      const double s = k / 7.0;
      addLeather(end + axis * (-0.05 * (1 - s)), axis, ring(spin + k * golden),
                 b.width * (0.9 + 0.2 * b.rng()) * (1 - 0.32 * s), 1.42 - 0.35 * s);
    }
    // Folded young leaves at the tip are still white all over.
    for (int k = 0; k < 3; k++)
      addSheet(b, end, ring(spin + 1 + k * tau / 3), 0.034 + 0.01 * b.rng(), 0.0095, back * 1.2,
               {.axis = axis, .from = 0.35, .to = 0.2, .widest = 0.5, .narrow = 0.6, .tip = 0.6, .cup = 0.7,
                .cols = 2, .rows = 4, .rib = 0});
    if (i % 2) continue;
    const double g = a + 0.8 * b.random();
    const V3 head = end + polar(g, 0.03 + 0.09 * q, 0.15 + 0.05 * b.rng());
    addPetiole(b, end, head, 0.0036, wool, {.bow = 0.04, .taper = 0.9});
    const V3 face = (polar(g, 0.55, 1) + polar(1.3, 0.35)).normalized();
    if (i % 8 != 4) {
      addDaisy(b, head + face * 0.008, face, 0.034 + 0.003 * b.rng(),
               {.rays = 40, .width = 0.058, .tint = accent.lerp(back * 1.2, 0.2), .disc = gold,
                .heart = Colour("#d07f12"), .size = 0.4, .dome = 0.14, .bract = wool, .florets = 60, .layers = 2});
      continue;
    }
    // Drumstick buds are covered in overlapping woolly scales.
    const double r = 0.015;
    const Frame rim(face);
    const V3 middle = head + face * (r * 0.7);
    b.bead(middle, r, r * 0.95, wool, {.axis = face, .rows = 6, .cols = 10});
    for (int k = 0; k < 44; k++) {
      const double z = -0.8 + 1.75 * k / 44;
      const V3 d = rim(k * golden) * sqrt(max(0.0, 1 - z * z)) + face * z;
      addSheet(b, middle + d * (r * 0.9), (face + d * -face.dot(d)).normalized(), r * 0.5, r * 0.16,
               wool.lerp(Colour("#7d6a5c"), 0.35 * b.rng()),
               {.axis = d.normalized(), .from = 1.1, .to = 1.7, .tip = 0.8, .tile = 0, .cols = 2, .rows = 2});
    }
  }
}

constexpr std::pair<std::string_view, Form> forms[] = {
    {"alpineLyallii", lyallii},         {"alpineHortensia", hortensia},
    {"alpineCirratum", cirratum},       {"alpineIxioides", ixioides},
    {"alpineSemicordata", semicordata}, {"alpineAurea", aurea},
    {"alpineEximia", eximia},           {"alpineGrandiceps", grandiceps},
    {"alpineFragrans", fragrans},       {"alpineCorymbifera", corymbifera},
    {"alpineSpeciosum", speciosum},     {"alpineRossii", rossii},
    {"alpineMacrophylla", macrophylla}, {"alpineAlbomarginata", albomarginata},
    {"alpineTaylorii", taylorii},       {"alpineInsignis", insignis},
};

}  // namespace

Form alpineForm(const Row& nature) {
  for (const auto& [name, form] : forms)
    if (nature.is("form", name)) return form;
  return nullptr;
}

}  // namespace treegen
