// Plants of meadows, waysides and the tundra, and cotton. Ported from nature/field.js.
#include "nature/forms.hpp"
#include "nature/parts.hpp"

namespace treegen {

using std::abs, std::cos, std::max, std::min, std::pow, std::sin, std::sqrt;

namespace {

const Colour white;

// Silky tufts hang from the bent tips of the culms. Each is a bundle of hairs over a small soft core, so it stays white
// and loose at any distance.
void cottonGrass(Brush& b) {
  const Colour silk = b.accent.lerp(white, 0.5), brown("#7a5a3c");
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + i * golden, q = sqrt((i + 0.5) / b.count), h = 0.7 + 0.28 * b.rng();
    const V3 foot = polar(a, 0.2 * q);
    const auto path = [&](double t) { return foot + upward * (h * t) + polar(a) * ((0.05 + 0.16 * q) * t * t); };
    b.sweep(path, [](double t) { return 0.0055 - 0.003 * t; }, b.base.lerp(brown, 0.12), {.rows = 6, .cols = 5});
    for (int k = 0; k < 6; k++) {
      const double length = 0.36 + 0.36 * b.rng();
      addSheet(b, foot, a + k * golden, length, b.width * 0.62, b.base,
               {.from = 0.08 + 0.12 * b.rng(), .to = 0.45 + 0.75 * b.rng(), .widest = 0.25, .narrow = 0.8, .tip = 1,
                .cup = 0, .fold = 0.35, .twist = b.random(), .cols = 2, .rows = 6});
    }
    const V3 top = path(1);
    const int heads = i % 3 ? 3 : 2;
    for (int k = 0; k < 2; k++)
      addSheet(b, top, a + k * 2.6, 0.06 + 0.05 * b.rng(), 0.006, b.base.lerp(brown, 0.6),
               {.from = 0.2 + 0.6 * k, .to = 0.8, .tip = 1, .cols = 2, .rows = 3});
    for (int k = 0; k < heads; k++) {
      const double d = a + k * tau / heads + 0.6 * b.random(), reach = 0.035 + 0.045 * b.rng();
      const V3 node = top + polar(d, reach, 0.012 - 0.022 * k);
      addHairBetween(b, top, node, 0.0035, brown, {.taper = 0.3}, 0.018);
      const double size = 0.068 + 0.02 * b.rng();
      b.bead(node, 0.0085, 0.011, brown, {.rows = 3, .cols = 5});
      b.bead(node + polar(d, 0.1, -0.46) * size, 0.021, size * 0.44, silk,
             {.axis = polar(d, 0.22, -1).normalized(), .rows = 4, .cols = 6, .tile = 2,
              .shape = [](double z, double) { return 1 + 0.12 * z; },
              .paint = [](double t, double, const Colour& c, const V3&) { return c * (0.94 + 0.06 * t); }});
      for (int j = 0; j < 46; j++) {
        const double e = d + j * golden, out = sqrt(std::fmod(j * 0.618, 1) + 0.03);
        const double length = size * (0.82 + 0.4 * b.rng());
        addHair(b, [&](double t) {
          return node + polar(e) * (length * out * (0.95 * t - 0.42 * t * t)) + polar(d) * (0.24 * length * t) +
                 upward * (length * (0.24 * sin(PI * t) * out - t * t * (0.98 - 0.5 * out) - 0.08 * t));
        }, 0.0068, silk, {.rows = 3, .tilt = 0.5 * b.random(), .taper = 0.8, .tile = 2});
      }
    }
  }
}

void avens(Brush& b) {
  constexpr double spread = 0.86;
  constexpr int leaves = 156;
  const Colour petal = b.accent.lerp(white, 0.55), gold("#f2b51f"), pollen("#f5cf52"), wood("#6d4b35"),
               heart("#b3b03e");
  for (int i = 0; i < 12; i++) {
    const double a = b.phase + i * golden;
    // The path draws a number each time, which makes the runners rough.
    b.sweep([&](double t) { return polar(a + 0.4 * t * b.random(), 0.02 + spread * 0.8 * t, 0.025); },
            [](double t) { return 0.012 - 0.007 * t; }, wood, {.rows = 4, .cols = 4});
  }
  // A flat mat of small scalloped leaves, dark above with a sunk midrib.
  for (int i = 0; i < leaves; i++) {
    const double a = b.phase + i * golden;
    const V3 at = polar(a, spread * sqrt((i + 0.3) / leaves), 0.03 + 0.05 * b.rng());
    const double open = 0.75 + 0.6 * b.rng(), direction = a + 1.6 * b.random(), length = 0.18 + 0.06 * b.rng();
    addSheet(b, at, direction, length, 0.046, b.base * (0.92 + 0.2 * b.rng()),
             {.from = open, .to = open + 0.45, .narrow = 0.6, .tip = 0.5, .cup = 0.1, .fold = 0.12, .tooth = 0.17,
              .cols = 2, .rows = 8, .rib = 0.22});
  }
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + 0.5 + i * golden, r = 0.7 * sqrt((i + 0.35) / b.count), h = 0.55 + 0.35 * b.rng();
    const auto path = [&](double t) { return polar(a, r + 0.07 * t * t, 0.04 + h * t); };
    b.sweep(path, [](double t) { return 0.011 - 0.003 * t; }, b.base.lerp(wood, 0.55), {.rows = 5, .cols = 5});
    const V3 axis = polar(a, 0.22 + 0.2 * b.random(), 1).normalized(), top = path(1);
    addFlower(b, top, 0.19, petal, {{8, 1, 1.35, 1, 0.31}},
              {.axis = axis, .tip = 0.5, .cup = 0.2, .stalk = 0.16,
               .petal = [](SheetStyle& o) { o.widest = 0.66, o.narrow = 0.3, o.rows = 6; }});
    addStamens(b, top, axis, 40, 0.085, 0.07, pollen, {.anther = gold, .width = 0.0062, .inner = 0.35});
    b.bead(top + axis * 0.018, 0.026, 0.026, heart, {.axis = axis, .rows = 3, .cols = 6});
  }
}

void crowberry(Brush& b) {
  const Colour wood("#7d4c37"), fresh = b.base.lerp(Colour("#93b344"), 0.55), bloom("#5b5f86");
  struct Shoot {
    Brush::Path path;
    double from;
    int needles;
  };
  std::vector<Shoot> shoots;
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + i * golden, reach = 0.95 + 0.6 * b.rng();
    const auto path = [=](double t) {
      return polar(a + 0.3 * sin(3 * t + i), 0.04 + reach * t,
                   0.035 + 0.05 * square(sin(5 * t + i)) + 0.2 * pow(t, 5));
    };
    b.sweep(path, [](double t) { return 0.018 - 0.012 * t; }, wood, {.rows = 9, .cols = 5});
    shoots.push_back({path, 0.12, 72});
    for (int k = 0; k < 7; k++) {
      const V3 root = path(0.12 + 0.118 * k);
      const double d = a + (k % 2 ? 1 : -1) * (0.65 + 0.5 * b.rng());
      const double length = 0.42 + 0.22 * b.rng(), rise = 0.12 + 0.3 * b.rng();
      const auto side = [=](double s) {
        return root + polar(d) * (length * s * (1 - 0.3 * s)) + upward * (rise * s * s + 0.03 * s);
      };
      addHair(b, side, 0.013, wood, {.rows = 4, .taper = 0.6});
      shoots.push_back({side, 0.04, 44});
    }
  }
  // Short plump needles clothe every shoot like a tiny conifer.
  for (const auto& [path, from, needles] : shoots) {
    const double spin = b.rng() * tau;
    for (int j = 0; j < needles; j++) {
      const double t = from + (1 - from) * (j + 0.5) / needles;
      const V3 at = path(t), tangent = (path(min(1.0, t + 0.03)) - path(t - 0.03)).normalized();
      const V3 dir = (polar(spin + j * golden, 0.86, 0.32) + tangent * 0.75).normalized();
      const Colour tint = b.base.lerp(fresh, t * t * (0.7 + 0.3 * b.rng()));
      addHair(b, [&](double s) { return at + dir * (0.082 * s); }, 0.021, tint,
              {.rows = 1, .tilt = 0.6 * b.random(), .taper = 0.5, .tile = 1});
    }
  }
  for (int i = 0; i < 34; i++) {
    const V3 at = shoots[size_t(i * 5 + 1) % shoots.size()].path(0.42 + 0.3 * b.rng());
    for (int k = 0; k < (i % 3 ? 1 : 2); k++)
      b.bead(at + polar(i * golden + 2.4 * k, 0.045, 0.035), 0.041, 0.04, b.accent,
             {.rows = 6, .cols = 8, .tile = 2, .paint = [&](double t, double, const Colour& c, const V3&) {
                return c.lerp(bloom, 0.22 * t) * (0.8 + 0.3 * t);
              }});
  }
}

void saxifrage(Brush& b) {
  constexpr int rosettes = 380, blooms = 78;
  const Cover spread(rosettes, 1.1, 0.5), open(blooms, 1.1, 0.5);
  const Mound surface = addMound(b, 1.1, 0.5, b.base, {.bumps = 0.04, .rows = 9, .cols = 36, .edge = 0.03});
  // Opposite scale leaves overlap in four ranks on tightly packed shoots.
  for (int i = 0; i < rosettes; i++) {
    const double a = b.phase + i * golden, q = spread(i);
    const V3 at = surface(a, q), axis = polar(a, 0.9 * q * q + 0.1 * b.random(), 1).normalized();
    const Colour tint = b.base.lerp(Colour("#8c5a3c"), 0.3 * pow(b.rng(), 3));
    for (int k = 0; k < 6; k++) {
      const bool is_inner = k > 3;
      const V3 dir = awayFrom(axis, polar(i + k * PI / 2 + (is_inner ? PI / 4 : 0))) + axis * (is_inner ? 1.1 : 0.42);
      const V3 root = at + axis * (is_inner ? 0.03 : 0.012);
      addHair(b, [&](double t) { return root + dir * (0.078 * t); }, 0.066, tint * (is_inner ? 1.35 : 1.05),
              {.taper = 0.85, .tile = 1});
    }
  }
  const Colour violet = b.accent.lerp(Colour("#a743b5"), 0.4), anther("#c9682f");
  for (int i = 0; i < blooms; i++) {
    const double a = b.phase + 1.1 + i * golden, q = open(i) * 0.97;
    const V3 at = surface(a, q), axis = polar(a, 0.85 * q * q + 0.2 * b.random(), 1).normalized();
    const V3 top = at + axis * (0.1 + 0.05 * b.rng());
    addHairBetween(b, at, top, 0.02, b.base.lerp(b.accent, 0.4), {.rows = 1, .taper = 0.2});
    addFlower(b, top, 0.145, b.varied(violet, 0.3), {{5, 0.55, 1.2, 1, 0.38}},
              {.axis = axis, .tip = 0.5, .cup = 0.22, .stalk = 0.22, .turn = i, .petal = [](SheetStyle& o) {
                 o.rows = 4, o.cols = 2, o.narrow = 0.4, o.widest = 0.6, o.light = {0.62, 1.1};
               }});
    addStamens(b, top, axis, 6, 0.05, 0.06, violet.lerp(white, 0.2), {.anther = anther, .width = 0.007, .inner = 0.3});
  }
}

// Wavy oval leaves at the foot and tall branched spires. The fruits form separate whorls with bare stem between them.
void dock(Brush& b) {
  constexpr int leaves = 15;
  const Colour& accent = b.accent;
  const Colour stalk = b.base.lerp(accent, 0.45);
  for (int i = 0; i < leaves; i++) {
    const double a = b.phase + i * golden, q = (i + 0.5) / leaves;
    const V3 foot = polar(a, 0.03), tip = polar(a, 0.12 + 0.07 * b.rng(), 0.08 + 0.08 * q);
    addHairBetween(b, foot, tip, 0.014, b.base.lerp(accent, 0.3), {.taper = 0.1, .tile = 1}, 0.03);
    const double direction = a + 0.3 * b.random();
    addSheet(b, tip, direction, 0.33 - 0.09 * q, 0.088, b.base,
             {.from = 0.5 + 0.55 * b.rng(), .to = 1.75 + 0.2 * b.random(), .widest = 0.32, .narrow = 0.72,
              .tip = 0.62, .cup = 0.1, .fold = 0.12, .back = 0.1, .wave = 0.11, .waves = 4, .rows = 9, .rib = 0.3});
  }
  const Colour fruit[] = {accent, accent.lerp(Colour("#c98a4a"), 0.5), accent.lerp(Colour("#8f9a4c"), 0.55)};
  const auto addWhorls = [&](const Brush::Path& path, double from, int n, double r, double size) {
    for (int k = 0; k < n; k++) {
      const V3 at = path(from + (1.01 - from) * k / n);
      const double ring = 1 - 0.5 * (double(k) / n);
      for (int j = 0; j < 7; j++) {
        const double d = k + j * tau / 7 + 0.4 * b.random();
        // Paired membranous wings hang on a thin stalk.
        const V3 root = at + polar(d, r * 0.2, 0.026 * b.random());
        const double length = r * ring * (1.15 + 0.5 * b.rng());
        addSheet(b, root, d, length, size * ring, fruit[(j + k) % 3],
                 {.from = 0.95 + 0.7 * b.rng(), .to = 2.5 + 0.4 * b.random(), .narrow = 0.35, .tip = 0.45,
                  .cup = 0.12, .tile = 2, .cols = 2, .rows = 2});
      }
    }
  };
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + 0.8 + i * golden, h = i ? 0.68 + 0.26 * b.rng() : 1;
    const auto path = [&](double t) {
      return polar(a, 0.03 + 0.17 * sqrt(double(i) / b.count) * t + 0.02 * sin(4 * t), h * t);
    };
    b.sweep(path, [](double t) { return 0.0085 - 0.0055 * t; }, stalk, {.rows = 9, .cols = 5});
    addWhorls(path, 0.52, 13, 0.03, 0.019);
    for (int k = 0; k < 2; k++) {
      addSheet(b, path(0.26 + 0.14 * k), a + k * 2.4 + 1, 0.19 - 0.05 * k, 0.038, b.base,
               {.from = 0.7, .to = 1.8, .widest = 0.38, .narrow = 0.35, .tip = 0.8, .wave = 0.1, .rows = 7});
      const V3 root = path(0.42 + 0.13 * k);
      const double d = a + 1 + k * 2.7, length = 0.3 * h;
      const auto side = [&](double t) { return root + polar(d) * (0.12 * sin(1.5 * t)) + upward * (length * t); };
      b.sweep(side, [](double t) { return 0.005 - 0.003 * t; }, stalk, {.rows = 5, .cols = 4});
      addWhorls(side, 0.18, 6, 0.027, 0.017);
    }
  }
}

void bindweed(Brush& b) {
  const Colour pink = b.accent.lerp(Colour("#ef9fc0"), 0.5), pale = b.accent.lerp(white, 0.35);
  const Colour star = b.accent.lerp(white, 0.6), throat("#dfe08c"), pollen("#f3eee0");
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + i * golden, reach = 0.62 + 0.42 * b.rng(), lift = i % 3 ? 0.12 : 0.4;
    // Weak stems trail, wind and lift their tips for something to climb.
    const auto path = [&](double t) {
      return polar(a + 0.5 * sin(2.6 * t + i), 0.04 + reach * t,
                   0.02 + lift * pow(t, 2.4) + 0.035 * square(sin(9 * t + i))) +
             polar(a + PI / 2) * (0.03 * sin(12 * t));
    };
    b.sweep(path, [](double t) { return 0.0085 - 0.004 * t; }, b.base.lerp(Colour("#8d6a4a"), 0.2),
            {.rows = 18, .cols = 5});
    for (int k = 0; k < 13; k++) {
      const V3 at = path((k + 0.7) / 13.4);
      const double d = a + (k % 2 ? 1 : -1) * (0.9 + 0.5 * b.rng());
      const V3 end = at + polar(d, 0.05, 0.05 + 0.05 * b.rng());
      addHairBetween(b, at, end, 0.006, b.base, {.rows = 1, .taper = 0.2});
      const double direction = d + 0.4 * b.random();
      addSheet(b, end, direction, 0.14 - 0.035 * (k / 13.0), 0.031, b.base,
               {.from = 0.95 + 0.4 * b.random(), .to = 1.65 + 0.3 * b.random(), .widest = 0.12, .narrow = 0.95,
                .tip = 0.75, .cup = 0.1, .fold = 0.18, .back = 0.62, .corner = 1.05, .rows = 7});
      if ((k + i) % 6 != 3) continue;
      const V3 top = at + polar(d + 2.2, 0.05, 0.13 + 0.07 * b.rng()), axis = polar(d + 1.6, 0.75, 1).normalized();
      addHairBetween(b, at, top, 0.006, b.base, {.tilt = 0.7, .taper = 0.2});
      for (int s = 0; s < 5; s++)
        addSheet(b, top, s * tau / 5, 0.022, 0.008, b.base,
                 {.axis = axis, .from = 0.7, .to = 0.3, .tip = 0.8, .cols = 2, .rows = 2});
      addFunnel(b, top, axis, 0.095, 0.075, pale, {.throat = throat, .star = i % 2 ? pink : star});
      addStamens(b, top + axis * 0.035, axis, 5, 0.012, 0.035, pollen, {.width = 0.0022});
    }
  }
}

void clover(Brush& b) {
  const Colour pale = b.base.lerp(Colour("#d7e2b4"), 0.55), blush = b.accent.lerp(Colour("#d58f9d"), 0.55);
  const int leaves = b.count * 4;
  for (int i = 0; i < leaves; i++) {
    const double a = b.phase + i * golden, r = 0.98 * sqrt((i + 0.4) / leaves);
    const V3 top = polar(a, r, 0.17 + 0.17 * b.rng() - 0.06 * r), foot = polar(a, r * 0.86);
    addHair(b, [&](double t) { return foot.lerp(top, t) + polar(a) * (0.03 * sin(PI * t)); }, 0.009, b.base,
            {.taper = 0.1});
    const double spin = a + b.random(), size = 0.092 + 0.03 * b.rng(), tilt = 1.25 + 0.2 * b.random();
    for (int j = 0; j < 3; j++)
      addSheet(b, top, spin + j * tau / 3, size, size * 0.47, b.base,
               {.from = tilt, .to = tilt + 0.3, .widest = 0.64, .narrow = 0.12, .tip = 0.45, .cup = 0.12, .fold = 0.1,
                .rows = 6, .paint = [&](double t, double x, const Colour& c) {
                  return c.lerp(pale, max(0.0, 1 - abs(t - 0.62 + 0.24 * abs(x)) * 9));
                }});
  }
  const double heads = b.count * 0.6;
  for (int i = 0; i < rounded(heads); i++) {
    const double a = b.phase + 0.9 + i * golden, r = 0.85 * sqrt((i + 0.4) / heads), h = 0.5 + 0.22 * b.rng();
    const auto path = [&](double t) { return polar(a, r + 0.04 * sin(3 * t), h * t); };
    b.sweep(path, 0.0058, b.base, {.rows = 4, .cols = 4});
    const V3 centre = path(1) + upward * 0.035;
    b.bead(centre, 0.04, 0.042, b.accent.lerp(b.base, 0.25), {.rows = 3, .cols = 7});
    // Slim pea florets stand on the crown and sag around the lower rim.
    for (int k = 0; k < 42; k++) {
      const double y = 1 - 1.6 * (k + 0.5) / 42, low = max(0.0, -y + 0.1), tilt = std::acos(y);
      addSheet(b, centre + polar(k * golden, sqrt(1 - y * y), y) * 0.03, k * golden, 0.058, 0.0165,
               b.accent.lerp(white, 0.6).lerp(blush, min(0.5, low * 0.8 + 0.08 * b.rng())),
               {.from = tilt, .to = tilt + (y > -0.2 ? -0.6 : 0.4), .narrow = 0.4, .cup = 0.7, .tile = 2, .cols = 2,
                .rows = 3});
    }
  }
}

// Every seed holds a flat star of hairs. Together the stars close a globe.
void addSeedClock(Brush& b, const V3& top) {
  constexpr int seeds = 110;
  const Colour down("#f6f4ec"), beak("#b8a583");
  b.bead(top + upward * 0.004, 0.02, 0.017, Colour("#a4824f"), {.rows = 4, .cols = 8});
  for (int k = 0; k < 9; k++)
    addSheet(b, top, k * tau / 9, 0.05, 0.007, b.base, {.from = 1.8, .to = 2.9, .tip = 1, .cols = 2, .rows = 3});
  for (int k = 0; k < seeds; k++) {
    const double y = 1 - 1.86 * (k + 0.5) / seeds;
    const V3 d = polar(k * golden, sqrt(1 - y * y), y), tip = top + d * 0.098;
    addHairBetween(b, top + d * 0.018, tip, 0.0024, k % 2 ? down : beak, {.rows = 1, .taper = 0.5});
    const V3 side = polar(k * golden + PI / 2), other = d.cross(side);
    for (int j = 0; j < 7; j++) {
      const double q = j * tau / 7 + k;
      const V3 end = tip + side * (0.03 * cos(q)) + other * (0.03 * sin(q)) + d * 0.014;
      addHairBetween(b, tip, end, 0.0026, down, {.rows = 1, .tilt = q, .taper = 0.7, .tile = 2});
    }
  }
}

void dandelion(Brush& b) {
  constexpr int leaves = 17, florets = 84;
  for (int i = 0; i < leaves; i++) {
    const double a = b.phase + i * golden, q = (i + 0.5) / leaves, length = 0.47 - 0.12 * q + 0.05 * b.random();
    // Backward teeth cut the strap almost to its midrib.
    addSheet(b, polar(a, 0.02, 0.012), a, length, 0.058, b.base,
             {.from = 0.75 - 0.35 * q + 0.2 * b.rng(), .to = 1.75 - 0.5 * q, .widest = 0.72, .narrow = 0.18,
              .tip = 0.8, .cup = 0.1, .fold = 0.16, .tooth = 0.62, .bite = 1.4, .curve = 0.12 * b.random(),
              .rows = 15, .rib = 0.26});
  }
  for (int i = 0; i < b.count; i++) {
    const bool is_clock = i % 3 == 1;
    const double a = b.phase + 0.7 + i * golden, h = (is_clock ? 0.8 : 0.5) + 0.2 * b.rng();
    const double r = 0.07 + 0.1 * sqrt(double(i) / b.count);
    const auto path = [&](double t) { return polar(a, 0.02 + r * t * (1.6 - 0.6 * t), h * t); };
    b.sweep(path, [](double t) { return 0.008 - 0.0015 * t; }, b.base.lerp(Colour("#a9685a"), 0.35),
            {.rows = 6, .cols = 6});
    const V3 top = path(1), axis = polar(a, 0.18, 1).normalized();
    if (is_clock) {
      addSeedClock(b, top);
      continue;
    }
    // Strap florets, widest and lowest at the rim, build a full dome.
    b.stem(top + axis * -0.012, top + axis * 0.028, 0.018, 0.028, b.base, {.cols = 9});
    for (int k = 0; k < 8; k++)
      addSheet(b, top, k * tau / 8, 0.045, 0.008, b.base,
               {.axis = axis, .from = 1.5, .to = 2.8, .tip = 1, .cols = 2, .rows = 3});
    for (int k = 0; k < florets; k++) {
      const double q = 1 - double(k) / florets, d = k * golden, tilt = 0.12 + 1.42 * pow(q, 0.75);
      addSheet(b, top + axis * 0.024 + polar(d, 0.02 * q), d, 0.046 + 0.05 * q, 0.0088,
               b.accent.lerp(Colour("#f09a12"), 0.4 * (1 - q)),
               {.axis = axis, .from = tilt * 0.75, .to = tilt + 0.12 * b.random(), .widest = 0.7, .narrow = 0.6,
                .tip = 0.35, .cup = 0.35, .tile = 2, .cols = 2, .rows = 3, .light = {0.82, 1.08}});
    }
  }
}

void addThistleHead(Brush& b, const V3& at, const V3& axis, double r, bool is_open, const Colour& spine) {
  constexpr int bracts = 46;
  const int florets = is_open ? 110 : 22;
  b.bead(at + axis * (r * 0.75), r * 0.82, r, b.base,
         {.axis = axis, .rows = 5, .cols = 9, .shape = [](double z, double) { return 1 - 0.18 * z; }});
  for (int k = 0; k < bracts; k++) {
    const double y = -0.8 + 1.6 * k / bracts;
    const V3 dir = awayFrom(axis, polar(k * golden));
    const V3 root = at + axis * (r * (0.75 + 0.95 * y)) + dir * (r * 0.76 * sqrt(1 - y * y));
    addSheet(b, root, dir, r * 0.62, r * 0.09, k % 3 ? b.base : spine,
             {.axis = axis, .from = 0.55 - 0.3 * y, .to = 1.25 - 0.6 * y, .widest = 0.1, .narrow = 1, .tip = 1.2,
              .cols = 1, .rows = 2});
  }
  for (int k = 0; k < florets; k++) {
    const double q = sqrt((k + 0.5) / florets), length = r * (is_open ? 1.45 : 0.45);
    const V3 dir = awayFrom(axis, polar(k * golden)), root = at + axis * (r * 1.6) + dir * (r * 0.42 * q);
    addHair(b, [&](double t) {
      return root + axis * (length * t * (1 - 0.34 * q * q)) + dir * (length * 0.72 * q * pow(t, 1.4));
    }, r * 0.1, b.accent.lerp(white, 0.25 * b.rng() * q), {.tilt = double(k), .taper = 0.35, .tile = 2});
  }
}

void thistle(Brush& b) {
  const Colour spine = b.base.lerp(Colour("#e9e2b8"), 0.6), edge = b.base.lerp(spine, 0.45);
  const auto addLeaf = [&](const V3& at, double d, double length, double from) {
    addSheet(b, at, d, length, length * 0.23, b.base,
             {.from = from, .to = from + 0.75, .widest = 0.38, .narrow = 0.55, .tip = 1.1, .cup = 0, .fold = 0.22,
              .wave = 0.12, .waves = 5, .tooth = 0.72, .bite = 1.2, .rows = 15, .rib = 0.3,
              .paint = [&](double, double x, const Colour& c) { return abs(x) == 1 ? c.lerp(spine, 0.55) : c; }});
  };
  for (int i = 0; i < 7; i++) {
    const double a = b.phase + i * golden, length = 0.27 + 0.05 * b.rng();
    addLeaf(polar(a, 0.02, 0.012), a, length, 0.95 + 0.2 * b.rng());
  }
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + i * golden, h = 0.66 + 0.22 * b.rng(), spread = 0.03 + 0.2 * sqrt(double(i) / b.count);
    const auto path = [&](double t) { return polar(a, 0.02 + spread * t, h * t); };
    b.sweep(path, [](double t) { return 0.0095 - 0.004 * t; }, b.base, {.rows = 8, .cols = 6});
    // Interrupted spiny wings run down the stem from every leaf.
    for (const double s : {0.0, PI / 2, PI, -PI / 2})
      b.patch(16, 1, 1, [&](double u, double t, int j, int) -> Brush::Dot {
        return {path(0.06 + 0.86 * t) + polar(a + s + 1.2 * t) * (0.005 + u * (j % 2 ? 0.013 : 0.004)),
                u > 0 && j % 2 ? edge : b.base};
      });
    for (int k = 0; k < 6; k++)
      addLeaf(path(0.16 + 0.13 * k), a + k * golden, 0.21 - 0.024 * k, 0.7 + 0.15 * b.rng());
    addThistleHead(b, path(1), polar(a, 0.16, 1).normalized(), 0.042, true, spine);
    const V3 root = path(0.74), axis = polar(a + 1.7, 0.5, 1).normalized(), end = root + axis * 0.13;
    b.stem(root, end, 0.0055, 0.005, b.base);
    addThistleHead(b, end, axis, 0.031, false, spine);
  }
}

void nettle(Brush& b) {
  constexpr int pairs = 9;
  const Colour catkin = b.base.lerp(b.accent, 0.6);
  for (int i = 0; i <= b.count; i++) {
    const double a = b.phase + i * golden, h = i ? 0.62 + 0.36 * b.rng() : 1, r = 0.2 * sqrt(double(i) / b.count);
    const auto path = [&](double t) { return polar(a, r * (0.55 + 0.5 * t) + 0.012 * sin(5 * t), h * t); };
    b.sweep(path, [](double t) { return 0.0075 - 0.004 * t; }, b.base.lerp(Colour("#86704e"), 0.2),
            {.rows = 9, .cols = 4});
    for (int k = 0; k < pairs; k++) {
      const double t = 0.17 + 0.82 * k / (pairs - 1), bend = pow(t, 4);
      const double size = 0.165 * (0.62 + 0.5 * sin(PI * min(1.0, t * 1.05))) * (k == pairs - 1 ? 0.5 : 1);
      const V3 at = path(t);
      for (const double s : {0.0, PI}) {
        const double d = a + s + k * PI / 2 + 0.2 * b.random();
        const V3 end = at + polar(d, 0.24, 0.13) * size;
        addHairBetween(b, at, end, 0.0045, b.base, {.rows = 1, .taper = 0.2});
        addSheet(b, end, d, size, size * 0.31, b.base * (0.85 + 0.35 * t),
                 {.from = 1.05 - 0.45 * bend, .to = 1.95 - 0.6 * bend, .widest = 0.26, .narrow = 0.75, .tip = 1.05,
                  .cup = 0.05, .fold = 0.16, .back = 0.1, .tooth = 0.24, .rows = 9});
        if (k < 4 || k > pairs - 2) continue;
        // Thin strings of catkins arch out from the axils and hang in the gaps.
        for (int w = 0; w < (k % 2 ? 1 : 2); w++) {
          const V3 out = polar(d + 0.6 * (w - 0.5) + PI / 5);
          const double length = 0.085 + 0.04 * b.rng();
          b.patch(9, 3, 3, [&](double u, double q, int j, int) -> Brush::Dot {
            const V3 centre = at + out * (length * 0.75 * sin(1.5 * q)) + upward * (length * (0.3 * q - 1.15 * q * q));
            return {centre + polar(u * tau) * ((j % 2 ? 0.0072 : 0.0028) * (1 - 0.6 * q)),
                    catkin * (j % 2 ? 1.1 : 0.85)};
          }, true);
        }
      }
    }
  }
}

void arcticWillow(Brush& b) {
  const Colour wood("#7a5a41"), young = b.base.lerp(Colour("#b7c08a"), 0.35), stigma("#ece3b0");
  const Colour rosy = b.accent.lerp(Colour("#b06a63"), 0.45);
  const auto addLeaves = [&](const Brush::Path& path, int n, double scale) {
    for (int k = 0; k < n; k++) {
      const double d = b.phase + k * golden + scale * 9;
      const V3 at = path(0.22 + 0.78 * (k + 0.5) / n), end = at + polar(d, 0.35, 0.65) * 0.07;
      addHairBetween(b, at, end, 0.011, young, {.rows = 1, .taper = 0.2});
      const double length = 0.24 * scale * (0.85 + 0.3 * b.rng());
      addSheet(b, end, d, length, 0.085 * scale, k % 4 ? b.base : young,
               {.from = 0.6 + 0.4 * b.rng(), .to = 1.35 + 0.3 * b.random(), .narrow = 0.3, .tip = 0.5, .fold = 0.08,
                .rows = 5});
    }
  };
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + i * golden, reach = 1.15 + 0.55 * b.rng();
    // Woody stems creep from a common rootstock. Only the tips turn up.
    const auto path = [&](double t) {
      return polar(a + 0.35 * sin(2.4 * t + i), 0.02 + reach * t,
                   0.03 + 0.035 * square(sin(5 * t + i)) + 0.34 * pow(t, 4));
    };
    b.sweep(path, [](double t) { return 0.036 - 0.026 * t; }, wood, {.rows = 9, .cols = 6});
    addLeaves(path, 9, 1);
    for (int k = 0; k < 2; k++) {
      const V3 root = path(0.36 + 0.28 * k);
      const double d = a + (k ? -0.9 : 0.95), length = 0.42 + 0.15 * b.rng();
      const auto side = [&](double t) { return root + polar(d) * (length * t) + upward * (0.3 * t * t); };
      b.sweep(side, [](double t) { return 0.018 - 0.01 * t; }, wood, {.rows = 5, .cols = 5});
      addLeaves(side, 6, 0.9);
      if ((i + k) % 2) continue;
      // Upright catkins bristle with pale stigmas on a woolly core.
      const V3 foot = side(0.75), top = foot + polar(d, 0.04, 0.17);
      addHairBetween(b, foot, top, 0.014, young, {.rows = 1, .taper = 0.1});
      b.bead(top + upward * 0.15, 0.042, 0.16, rosy,
             {.rows = 6, .cols = 7, .shape = [](double z, double) { return 1 - 0.18 * z; }});
      for (int j = 0; j < 40; j++) {
        const double y = (j + 0.5) / 40;
        const V3 e = polar(j * golden, 1, 0.45).normalized();
        const V3 at = top + upward * (0.02 + 0.27 * y) +
                      polar(j * golden, 0.036 * sqrt(max(0.0, 1 - pow(2 * y - 1, 4))));
        addHair(b, [&](double t) { return at + e * (0.042 * t); }, 0.012, j % 3 ? b.accent : stigma,
                {.rows = 1, .tilt = double(j), .taper = 0.4});
      }
    }
  }
}

// The open husk is a dry star. Four or five locks of lint swell out of it.
void addBoll(Brush& b, const V3& at, const V3& axis, int i) {
  const Colour husk("#8a6746"), lint = b.accent.lerp(white, 0.6);
  const int locks = 4 + i % 2;
  for (int j = 0; j < locks; j++) {
    const V3 dir = awayFrom(axis, polar(j * tau / locks + i));
    addSheet(b, at, dir, 0.066, 0.021, husk,
             {.axis = axis, .from = 0.8, .to = 2.1, .widest = 0.35, .narrow = 0.5, .tip = 1, .cup = 0.3, .tile = 0,
              .cols = 2, .rows = 5});
    b.bead(at + axis * 0.032 + dir * 0.023, 0.027, 0.034, lint,
           {.axis = (axis + dir * 0.55).normalized(), .rows = 8, .cols = 12, .tile = 2,
            .shape = [=](double z, double q) {
              return 1 + 0.12 * sin(3 * q + 5 * z + j) + 0.09 * sin(5 * q - 11 * z);
            },
            .paint = [](double t, double, const Colour& c, const V3&) { return c * (0.9 + 0.1 * t); }});
  }
}

void cotton(Brush& b) {
  const Colour bark("#7b5745");
  b.sweep([&](double t) { return polar(b.phase, 0.012 * sin(5 * t), 0.94 * t); },
          [](double t) { return 0.017 - 0.012 * t; }, bark, {.rows = 8, .cols = 8});
  const auto addLeaf = [&](const V3& at, double d, double r) {
    const V3 end = at + polar(d, 0.6, 0.3) * r;
    addHairBetween(b, at, end, 0.006, b.base, {.taper = 0.2});
    addFan(b, end, d, r, b.base,
           {.depth = 0.52, .teeth = 1, .tooth = 0, .span = 2.5, .tilt = 1.75 + 0.35 * b.random(), .droop = 0.3,
            .basal = 0.72, .round = 1.3});
  };
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + i * golden, t = (i + 0.5) / b.count;
    const V3 start = polar(b.phase, 0, 0.16 + 0.74 * t);
    const V3 end = polar(a, 0.35 * (1 - 0.55 * t * t), start.y + 0.09 + 0.08 * b.rng());
    const auto path = [&](double u) { return start.lerp(end, u) + polar(a + PI / 2) * (0.03 * sin(7 * u)); };
    b.sweep(path, [](double u) { return 0.0075 - 0.004 * u; }, bark, {.rows = 6, .cols = 5});
    for (int k = 1; k < 5; k++) {
      const double d = a + (k % 2 ? 1.1 : -1.1) + 0.3 * b.random();
      addLeaf(path(k / 4.6), d, (0.105 - 0.02 * t) * (0.85 + 0.3 * b.rng()));
    }
    addLeaf(start + upward * -0.03, a + 2.4, 0.11);
    addBoll(b, end, polar(a, 0.35, 0.95).normalized(), i);
    if (i % 3) continue;
    const V3 node = path(0.55), at = node + polar(a + 1.4, 0.05, 0.06);
    b.stem(node, at, 0.005, 0.004, bark);
    addBoll(b, at, polar(a + 1, 0.35, 0.95).normalized(), i);
  }
}

}  // namespace

Form fieldForm(const Row& nature) {
  const std::string_view f = nature.text("form");
  return f == "cottonGrass" ? cottonGrass
         : f == "avens"     ? avens
         : f == "crowberry" ? crowberry
         : f == "saxifrage" ? saxifrage
         : f == "dock"      ? dock
         : f == "bindweed"  ? bindweed
         : f == "clover"    ? clover
         : f == "dandelion" ? dandelion
         : f == "thistle"   ? thistle
         : f == "nettle"    ? nettle
         : f == "arctic"    ? arcticWillow
         : f == "cotton"    ? cotton
                            : nullptr;
}

}  // namespace treegen
