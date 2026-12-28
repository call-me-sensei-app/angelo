// Climbers, garden flowers and shrubs of dry country. Ported from nature/bower.js.
#include "nature/forms.hpp"
#include "nature/organs.hpp"

namespace treegen {

using std::abs, std::cos, std::max, std::min, std::pow, std::sin, std::sqrt;

namespace {

const Colour white;

// A pinnate leaf with paired leaflets and one at the tip.
struct PinnateStyle {
  double sag = 0.12;
  int rows = 4;
  double power = 0.75, splay = 1.05;
};
void addPinnate(Brush& b, const V3& at, double a, double length, double pitch, int pairs, double size, double width,
                const Colour& colour, const PinnateStyle& style = {}) {
  const double d = 1 / sqrt(1 + pitch * pitch);
  const auto path = [&](double t) {
    return at + polar(a, d, d * pitch) * (length * t) + upward * (-style.sag * length * t * t);
  };
  b.sweep(path, [&](double t) { return size * 0.04 * (1 - 0.6 * t); }, colour, {.rows = 3, .cols = 3, .tile = 3});
  const LeafStyle leaf{.rows = style.rows, .cols = 2, .fold = 0.3, .power = style.power};
  for (int i = 0; i < pairs; i++) {
    const V3 node = path(0.32 + 0.6 * i / max(1.0, pairs - 0.5));
    for (const int s : {-1, 1}) {
      const double reach = size * (0.85 + 0.2 * b.rng()), rise = pitch * 0.4 + 0.15 * b.random();
      addRay(b, node, a + s * style.splay, reach, rise, width, b.varied(colour, 0.3), leaf);
    }
  }
  addRay(b, path(0.97), a, size, pitch * 0.4 - 0.1, width, b.varied(colour, 0.3), leaf);
}

// --- Climbers -----------------------------------------------------------------

// The margin of a blade with five toothed lobes and an open notch at the stalk.
Outline palmate(double deep, double teeth) {
  return [=](double t, double, double) -> Rim {
    const double q = 2.72 * pow(1 - t, 0.95), size = 0.62 + 0.38 * square(cos(q * 0.62));
    const double r = size * (1 - deep + deep * cos(q * 5.7)) * (1 + teeth * (int(rounded(t * 14)) % 2 ? 1 : -1));
    return {r * cos(q), max(0.0, r * sin(q) * 0.92)};
  };
}

// Leaves turn their faces outwards and hang from the stalk.
void addVineLeaf(Brush& b, const V3& at, double dir, double length, const Colour& wood) {
  const bool is_pothos = b.form == "pothos", is_grape = b.form == "grape";
  const V3 hand = at + polar(dir, 1, 0.55).normalized() * (length * (is_pothos ? 0.55 : 0.6));
  b.stem(at, hand, 0.0021, 0.0016, is_pothos ? wood : b.base.lerp(Colour("#a0604a"), 0.35), {.cols = 3});
  const V3 down = polar(dir + 0.3 * b.random(), 0.75, -0.95).normalized();
  const double size = (is_pothos ? 2.35 : is_grape ? 2.1 : 1.75) * b.width * (0.8 + 0.4 * b.rng());
  if (is_pothos) {
    // Yellow marbling streaks break up into uneven patches, stronger on some leaves.
    const double gold = 0.2 + 0.8 * b.rng();
    std::array<double, 84> streaks;
    for (double& streak : streaks) streak = b.rng();
    addLamina(b, hand, down, size, b.varied(b.base.lerp(Colour("#4f9c35"), 0.6), 0.4),
              {.outline = heartOutline({.lobe = 0.2, .width = 0.4, .sharp = 0.85, .gap = 0.03}), .rows = 11, .cols = 6,
               .droop = 0.12, .fold = 0.24, .quilt = 0.008, .wave = 0.03, .axis_row = heartAxis,
               .paint = [&](double, double x, const Colour& c, int k) {
                 const double fine = streaks[size_t(k * 7 + int(rounded(3 * x + 3)))],
                              broad = streaks[size_t((k >> 1) * 7 + (x > 0 ? 6 : 0))];
                 return c.lerp(b.accent, 0.85 * clamp(((0.65 * fine + 0.35 * broad) * gold * 1.7 - 0.62) * 2.6));
               }});
    return;
  }
  addLamina(b, hand, down, size, b.varied(b.base, 0.4),
            {.outline = is_grape ? palmate(0.12, 0.05) : palmate(0.24, 0), .rows = 14, .cols = 6, .droop = 0.12,
             .fold = 0.12, .quilt = 0.008, .wave = is_grape ? 0.06 : 0.03,
             .axis_row = [](double y) { return pow(max(0.0, (y - 0.3) / 0.7), 1.1); },
             .vein = b.base.lerp(Colour("#cfdc9a"), b.form == "ivy" ? 0.28 : 0.35)});
}

// Dense trusses of small, soft, many-petalled rosettes.
void addRoses(Brush& b, const V3& at, double dir, int count) {
  for (int k = 0; k < count; k++) {
    const double q = dir + 0.9 + k * golden;
    const V3 end = at + polar(q, 0.022 + 0.017 * sqrt(k), 0.035 + 0.012 * b.random());
    b.stem(at, end, 0.0012, 0.0012, b.base, {.cols = 3});
    const double radius = 0.027 * (0.85 + 0.3 * b.rng());
    addCorolla(b, end, radius, b.accent.lerp(Colour("#ffd93f"), 0.45).lerp(Colour("#fff3b8"), 0.35 * b.rng()),
               {.axis = polar(q, 0.75, 0.7).normalized(), .petals = 6, .layers = 2, .cup = 0.25, .width = 0.36,
                .round = 6, .throat = b.accent * 0.88, .rows = 3, .cols = 2, .inner = 0.55, .square = 0.7,
                .dome = 0.12, .spin = k});
  }
}

// Separate round berries with a pale bloom taper towards the tip.
void addGrapes(Brush& b, const V3& top, double length) {
  const Colour bloom("#9a9bc4"), grey("#7f7fae");
  for (int k = 0; k < 38; k++) {
    const double s = (k + 0.5) / 38, r = 0.0098 * (0.9 + 0.2 * b.rng());
    const V3 at = top + upward * (-length * (0.12 + 0.88 * s)) + polar(k * golden) * (0.031 * (1 - 0.82 * s) + 0.004);
    b.bead(at, r, r, b.varied(b.accent.lerp(grey, 0.12 + 0.2 * b.rng()), 0.5),
           {.rows = 5, .cols = 6, .paint = [&](double t, double, const Colour& c, const V3&) {
              return c.lerp(bloom, 0.28 * t) * (0.9 + 0.2 * t);
            }});
  }
}

void addWisteria(Brush& b, const V3& top, double length) {
  const Colour pale = b.accent.lerp(white, 0.3), deep = b.accent.lerp(Colour("#5b3fa6"), 0.55);
  constexpr double standard[] = {0.25, 0.85, 0.5}, keel[] = {0.15, 0.42, 0.08};
  for (int k = 0; k < 52; k++) {
    const double s = (k + 0.5) / 52, q = k * golden, reach = 0.03 * (1 - 0.78 * s) + 0.005,
                 size = 0.0215 * (1 - 0.6 * s);
    const V3 node = top + upward * (-length * (0.04 + 0.96 * s)), at = node + polar(q, 1, 0.25) * reach;
    addNeedle(b, node, polar(q, 1, 0.25).normalized(), reach, 0.0016, b.base);
    const V3 out = polar(q), side = polar(q + PI / 2);
    // A pale upright standard stands behind a violet keel.
    b.patch(2, 2, 2, [&](double u, double y, int j, int) -> Brush::Dot {
      const double x = 2 * u - 1;
      return {at + upward * (size * (1.1 * y - 0.1)) + side * (size * x * standard[j]) +
                  out * (size * (0.25 * y - 0.25 * x * x)),
              pale.lerp(white, 0.3 * y)};
    });
    b.patch(2, 2, 2, [&](double u, double y, int j, int) -> Brush::Dot {
      const double x = 2 * u - 1;
      return {at + out * (size * y * 0.95) + side * (size * x * keel[j]) +
                  upward * (size * (-0.35 * y - 0.35 * x * x + 0.1)),
              deep * (0.95 + 0.25 * y)};
    });
  }
}

// Giant woody pods twist as they hang, pinched between their seeds.
void addPod(Brush& b, const V3& top, double a, const Colour& wood) {
  const V3 hub = top + polar(a, 0.05);
  const Colour skin("#6b4528");
  b.stem(top, hub, 0.004, 0.004, wood);
  b.patch(27, 6, 3, [&](double u, double t) -> Brush::Dot {
    const double x = 2 * u - 1, q = a + 2.6 * t, seed = abs(sin(9 * PI * t));
    const double wide = x * 0.0215 * (0.62 + 0.38 * seed) * min(1.0, 9 * t + 0.2) * min(1.0, 9 * (1 - t) + 0.15);
    return {hub + upward * (-0.25 * t) + polar(q) * wide +
                polar(q + PI / 2) * (0.0065 * seed * (1 - x * x) + 0.012 * sin(5 * t)),
            skin * (0.72 + 0.45 * seed * (1 - 0.4 * x * x))};
  });
}

// Each one has its own stem, leaf and flower or fruit.
void climbers(Brush& b) {
  const std::string_view f = b.form;
  const bool is_pothos = f == "pothos", is_liana = f == "liana", is_rose = f == "climbingRose", is_grape = f == "grape",
             is_wisteria = f == "wisteria";
  const Colour wood(is_pothos  ? "#6f9a45"
                    : is_grape ? "#7a5c42"
                    : is_liana ? "#6e5540"
                    : is_rose  ? "#6d6a45"
                               : "#7a6350");
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + i * golden, h = i ? 0.68 + 0.32 * b.rng() : 1;
    const auto path = [&](double t) {
      return V3{(i - (b.count - 1) * 0.5) * 0.068 + 0.077 * sin((is_liana ? 6 : 9) * t + a) +
                    0.035 * cos((is_liana ? 11 : 16) * t + 3 * a),
                t * h, 0.077 * cos(7 * t + a) + 0.021 * sin((is_liana ? 12 : 23) * t - a)};
    };
    SweepStyle stem{.rows = 38, .cols = is_liana ? 8 : 6};
    if (is_liana) {
      // Old lianas are flattened and twisted like a rope.
      stem.sculpt = [](const V3& place, const V3& centre, double t, double q) {
        return centre.lerp(place, 1 + 0.3 * cos(2 * q + 34 * t) + 0.08 * cos(5 * q));
      };
      stem.paint = [](double t, double q, const Colour& c, const V3&) {
        return c * (0.95 + 0.2 * cos(2 * q + 34 * t));
      };
    }
    b.sweep(path, [&](double t) {
      return (is_liana ? 0.0155 : is_pothos ? 0.0062 : 0.0065) * (1 - (is_liana ? 0.6 : 0.73) * t);
    }, wood, stem);
    const int nodes = is_liana ? 15 : is_rose ? 25 : 24;
    for (int j = 1; j < nodes; j++) {
      const double t = is_liana ? 0.56 + 0.44 * j / nodes : double(j) / nodes, dir = a + j * 2.93,
                   length = b.width * (1.27 + b.rng());
      const V3 at = path(t);
      if (is_wisteria) {
        addPinnate(b, at, dir, 0.14 * (0.8 + 0.4 * b.rng()), 0.25, 5, 0.05, 0.0105,
                   b.base.lerp(Colour("#7fae4e"), 0.35), {.sag = 0.4, .rows = 3});
      } else if (is_liana) {
        // Bipinnate leaves: two forked stalks with a few broad leaflets each.
        const V3 tip = at + polar(dir) * (length * 0.5) + upward * (length * 0.24);
        b.stem(at, tip, 0.0022, 0.0018, b.base, {.cols = 3});
        for (const int s : {-1, 1})
          addPinnate(b, tip, dir + s * 0.7, 0.1, 0.05, 4, 0.047, 0.0135, b.base, {.sag = 0.3, .rows = 3});
      } else if (is_rose) {
        addPinnate(b, at, dir, 0.075 * (0.8 + 0.5 * b.rng()), 0.35, 1 + j % 2, 0.055, 0.0115, b.base,
                   {.rows = 3, .power = 0.9, .splay = 0.85});
        if (t > 0.24) addRoses(b, at, dir, j % 3 == 0 ? 3 : j % 3 == 1 ? 2 : 0);
      } else {
        addVineLeaf(b, at, dir, length, wood);
      }
      if (t < 0.42 || !(is_grape || is_wisteria) || j % 6) continue;
      // Fruit and flowers hang clear of the leaves on the open side.
      const double hang = is_grape ? 0.135 : 0.3 + 0.1 * b.rng();
      const V3 top = at + polar(dir) * 0.03 + V3{0, 0, is_grape ? 0.075 : 0.05};
      b.stem(at, top, 0.0022, 0.002, b.base, {.cols = 4});
      b.stem(top, top + upward * -hang, 0.0021, 0.001, b.base.lerp(Colour("#a9b36a"), 0.4), {.cols = 4});
      (is_grape ? addGrapes : addWisteria)(b, top, hang);
    }
    if (is_liana && i < 3) addPod(b, path(0.74 - 0.08 * i), a + 1.2, wood);
  }
}

// --- Dry country --------------------------------------------------------------

// Grass tree. A charred trunk of packed leaf bases, a round crown of wiry leaves over a dead skirt, and a tall, furry
// flower spike.
void grassTree(Brush& b) {
  constexpr double h = 0.4;
  const Colour straw("#7d6448"), dead("#a58a5c"), old("#6f5b44"), green("#6c8a56"), cream("#f2ead0");
  const auto scales = [](double t, double a) { return cos(10 * a + rounded(t * 26) * PI); };
  b.sweep([&](double t) { return polar(b.phase, 0.02 * sin(3 * t), h * t); },
          [](double t) { return 0.082 * (1 + 0.14 * pow(1 - t, 4) + 0.05 * sin(5 * t)); }, Colour("#3a3029"),
          {.rows = 26, .cols = 20,
           .sculpt = [&](const V3& place, const V3& centre, double t, double a) {
             return centre.lerp(place, 1 + 0.075 * scales(t, a));
           },
           .paint = [&](double t, double a, const Colour& c, const V3&) {
             return (c * (0.75 + 0.5 * (0.5 + 0.5 * scales(t, a)))).lerp(straw, 0.3 * max(0.0, cos(3 * a + 5 * t)));
           }});
  const V3 at = polar(b.phase, 0.003, h);
  constexpr int leaves = 640;
  for (int i = 0; i < leaves; i++) {
    const double y = -0.86 + 1.84 * (double(i) / leaves), a = i * golden, ring = sqrt(max(0.0, 1 - y * y));
    const bool is_dead = y < -0.32;
    const V3 dir = polar(a, ring, y).normalized();
    const double length = (is_dead ? 0.36 : 0.43) * (0.85 + 0.25 * b.rng()), sag = is_dead ? 0.1 : 0.16 * ring;
    const double blend = b.rng();
    const Colour tint = b.varied(is_dead ? dead.lerp(old, blend * 0.7) : b.base.lerp(green, 0.5 * blend), 0.4);
    addStrand(b, [&](double s) {
      return at + dir * (length * s + 0.02) + upward * (0.03 - sag * length * 2.2 * s * s);
    }, 0.0068, tint, {.rows = 4, .side = polar(a + PI / 2, 1, 0.4 * b.random())});
  }
  const V3 lean = polar(b.phase + 1, 0.03);
  b.sweep([&](double t) { return at + upward * (0.56 * t) + lean * t; }, 0.0125, b.base.lerp(Colour("#8a7a50"), 0.6),
          {.rows = 4, .cols = 7, .tile = 3});
  const auto tufts = [](double t, double a) { return cos(5 * a + rounded(t * 60) * PI); };
  b.sweep([&](double t) { return at + upward * (0.54 + 0.56 * t) + lean * (1 + t); },
          [](double t) {
            return 0.0235 * min(1.0, 0.5 + 8 * t) * sqrt(max(0.001, 1 - square(max(0.0, (t - 0.86) / 0.14))));
          },
          b.accent.lerp(Colour("#7a5a36"), 0.55),
          {.rows = 60, .cols = 10, .tile = 3,
           .sculpt = [&](const V3& place, const V3& centre, double t, double a) {
             return centre.lerp(place, 1 + 0.13 * tufts(t, a));
           },
           .paint = [&](double t, double a, const Colour& c, const V3&) {
             const double tuft = tufts(t, a);
             return (c * (0.78 + 0.4 * (0.5 + 0.5 * tuft))).lerp(cream, tuft > 0.5 && t > 0.3 && t < 0.8 ? 0.5 : 0);
           }});
}

// A small round leaf on eight outline points, tilted about its own axis.
void addDisc(Brush& b, const V3& at, const V3& dir, double size, const Colour& colour) {
  constexpr double wide[] = {0.12, 0.46, 0.44, 0.2}, along[] = {0, 0.34, 0.76, 1};
  const V3 flat = dir.cross(upward).normalized(), n = flat.cross(dir).normalized();
  const V3 side = (flat + n * (0.5 * b.random())).normalized();
  b.patch(3, 1, 3, [&](double u, double t, int j, int) -> Brush::Dot {
    return {at + dir * (size * along[j]) + side * ((2 * u - 1) * wide[j] * size) + n * (0.3 * size * t * (1 - t)),
            colour * (0.88 + 0.16 * t)};
  });
}

// Old man saltbush. Small mealy leaves cover a dense, rounded crown.
void saltbush(Brush& b) {
  const Colour wood("#8b7a66"), silver = b.base.lerp(Colour("#c3ccb8"), 0.5),
               fruit = b.accent.lerp(Colour("#c9b48a"), 0.5);
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + i * golden, u = sqrt((i + 0.5) / b.count);
    const double top = 0.92 * sqrt(1 - 0.62 * u * u) * (0.9 + 0.14 * b.rng());
    const auto path = [&](double t) {
      return polar(a + 0.25 * sin(3 * t + i), 0.05 * u + (0.62 * u - 0.05 * u) * pow(t, 0.9), top * pow(t, 1.15));
    };
    b.sweep(path, [](double t) { return 0.0085 * (1 - 0.75 * t); }, wood, {.rows = 6, .cols = 4, .tile = 3});
    for (int k = 0; k < 10; k++) {
      const double t = 0.24 + 0.76 * k / 9, q = a + k * golden, length = (0.2 - 0.07 * t) * (0.8 + 0.4 * b.rng());
      const V3 from = path(t), dir = polar(q, 1, 0.35 + 0.9 * b.rng()).normalized();
      addNeedle(b, from, dir, length, 0.006, wood);
      for (int j = 0; j < 7; j++) {
        const double size = 0.056 * (0.72 + 0.5 * b.rng());
        const V3 out = polar(q + j * golden, 1, 0.2 + 0.9 * b.random()).normalized();
        addDisc(b, from + dir * (length * (0.12 + 0.13 * j)), out, size,
                b.varied(silver.lerp(b.accent, 0.4 * b.rng()), 0.6));
      }
      for (int j = 0; t > 0.8 && k % 2 && j < 5; j++)
        b.bead(from + dir * (length * (0.8 + 0.09 * j)), 0.011, 0.011, b.varied(fruit), {.rows = 2, .cols = 4});
    }
  }
}

// Sturt's desert pea. Heads of long, pointed scarlet flowers droop around the top of a stalk, each with a glossy black
// boss.
void desertPea(Brush& b) {
  const Colour green = b.base.lerp(Colour("#9fb09a"), 0.55), ink("#0d090c"), gleam("#5a4a66");
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + i * golden, r = sqrt((i + 0.3) / b.count);
    const auto path = [&](double t) {
      return polar(a + 0.3 * sin(4 * t + i), r * (0.12 + 0.85 * t), 0.03 + 0.07 * sin(PI * t));
    };
    b.sweep(path, [](double t) { return 0.0085 * (1 - 0.5 * t); }, green.lerp(Colour("#a56a52"), 0.4),
            {.rows = 8, .cols = 5, .tile = 3});
    for (int k = 0; k < 8; k++)
      addPinnate(b, path(0.12 + 0.125 * k), a + k * 2.5, 0.24, 1 + 0.5 * b.random(), 5, 0.085, 0.019, green,
                 {.sag = 0.35, .rows = 2, .power = 0.5, .splay = 1.15});
    const V3 foot = path(0.5 + 0.35 * b.rng());
    V3 top = foot + polar(a + 1, 0.06);
    top.y = 0.44 + 0.08 * b.rng();
    addPetiole(b, foot, top, 0.0085, green.lerp(Colour("#8a6a50"), 0.3), {.bow = 0.02, .cols = 5});
    for (int k = 0; k < 6; k++) {
      const double q = a + k * tau / 6;
      const V3 at = top + polar(q, 0.052, 0.005 - 0.02 * (k % 2)), out = polar(q);
      b.stem(top, at, 0.0045, 0.005, green, {.cols = 4});
      // The standard sweeps up to a point. The keel is a long hanging beak.
      addRay(b, at, q, 0.2, 2.6, 0.034, b.accent,
             {.rows = 7, .cols = 4, .tile = 3, .arch = 0.03, .fold = 0.5, .power = 0.7, .flare = -0.6,
              .paint = [&](double u, double, const Colour&) { return b.accent * (0.95 + 0.2 * u); }});
      addRay(b, at + out * 0.012, q, 0.235, -3.1, 0.026, b.accent,
             {.rows = 7, .cols = 4, .tile = 3, .arch = -0.035, .fold = 1, .power = 0.6, .flare = -0.9,
              .paint = [&](double u, double, const Colour&) { return b.accent * (0.86 + 0.25 * u); }});
      for (const int s : {-1, 1})
        addRay(b, at + out * 0.01, q + s * 0.55, 0.1, -1.6, 0.0125, b.accent,
               {.rows = 4, .cols = 2, .tile = 3, .arch = -0.01, .fold = 0.5});
      b.bead(at + polar(q, 0.026, 0.012), 0.0235, 0.031, ink,
             {.axis = polar(q, 0.35, 1).normalized(), .rows = 6, .cols = 9,
              .paint = [&](double t, double x, const Colour&, const V3&) {
                return ink.lerp(gleam, 0.35 * pow(max(0.0, cos(x)), 6) * sin(PI * t));
              }});
    }
  }
}

// A curved flower with two lips. The lower one rolls back below the stamens.
void addEmuFlower(Brush& b, const V3& at, double s) {
  const Colour yellow("#f0cf62"), cream("#f1ddb0");
  const V3 out = polar(s, 1, 0.12).normalized(), root = at + polar(s, 1, -0.5) * 0.032;
  b.stem(at, root, 0.0016, 0.0016, b.base, {.cols = 3});
  const Colour pink = b.varied(b.accent, 0.35);
  const double size = 0.062;
  addTrumpet(b, root, out, size, 0.0105, pink.lerp(yellow, 0.12),
             {.flare = 1.15, .lobes = 2, .sag = 0.12, .rows = 4, .cols = 6, .cut = 0.1, .tip = pink});
  const V3 mouth = root + out * (size * 0.93) + upward * -0.006;
  for (const double e : {-0.4, 0.4})
    addRay(b, mouth, s + e, 0.026, 0.75, 0.0065, pink, {.rows = 3, .cols = 2, .tile = 2, .arch = 0.004});
  // The lower lip, reflexed under the tube, with its paler spotted face.
  b.patch(4, 2, 2, [&](double u, double t) -> Brush::Dot {
    const double x = 2 * u - 1;
    return {mouth + out * (0.014 * sin(2.9 * t)) + upward * (-0.016 * (1 - cos(2.6 * t))) +
                polar(s + PI / 2) * (x * 0.007 * (1 - 0.5 * t)),
            t == 0.5 && x != 0 ? pink * 0.4 : pink.lerp(yellow, 0.35)};
  });
  for (int z = 0; z < 3; z++)
    addNeedle(b, mouth, (out + polar(s + z - 1, 0.25, 0.25 * b.random())).normalized(), 0.034, 0.0022, cream);
}

// Emu bush. Narrow leaves on fine twigs.
void emuBush(Brush& b) {
  const Colour wood("#83705a"), green("#7d9a55");
  const int stems = b.count + 1;
  for (int i = 0; i < stems; i++) {
    const double a = b.phase + i * golden, u = sqrt((i + 0.4) / stems),
                 h = 0.96 * sqrt(1 - 0.55 * u * u) * (0.86 + 0.18 * b.rng());
    const auto path = [&](double t) {
      return polar(a + 0.2 * sin(4 * t + i), 0.05 * u + 0.6 * u * t, h * pow(t, 1.1));
    };
    b.sweep(path, [](double t) { return 0.0092 * (1 - 0.75 * t); }, wood, {.rows = 7, .cols = 5, .tile = 3});
    for (int k = 0; k < 11; k++) {
      const double q = a + k * golden, length = 0.17 * (0.7 + 0.5 * b.rng());
      const V3 from = path(0.2 + 0.078 * k), dir = polar(q, 1, 0.6 + 0.7 * b.rng()).normalized();
      addNeedle(b, from, dir, length, 0.0055, wood);
      for (int j = 0; j < 7; j++) {
        const double size = 0.08 * (0.8 + 0.35 * b.rng()), pitch = 0.45 + 0.6 * b.random();
        addRay(b, from + dir * (length * (0.14 + 0.165 * j)), q + j * golden, size, pitch, 0.0092,
               b.varied(b.base.lerp(green, 0.35 * b.rng())), {.rows = 3, .cols = 2, .arch = 0.006, .fold = 0.3});
      }
      if (k % 2 != i % 2) addEmuFlower(b, from + dir * (length * 0.55), q + 1.3);
    }
  }
}

// --- Garden flowers -----------------------------------------------------------

// Radius, petals in the outer whorl, whorls, cup, petal width, end shape, inner size and so on, and the rows and
// columns of a petal.
struct Double {
  std::string_view form;
  double radius;
  int petals, layers;
  double cup, width, round, inner, dome, bowl, curl, ruffle;
  int rows, cols;
};
constexpr Double doubles[] = {
    {"rose", 0.112, 6, 6, 0.8, 0.58, 8, 0.4, 0.1, 0.9, 0.1, 0.02, 5, 4},
    {"peony", 0.165, 8, 6, 0.95, 0.46, 8, 0.55, 0.14, 1, 0.06, 0.06, 4, 4},
    {"dahlia", 0.145, 15, 7, 0.06, 0.185, 3, 0.3, 0.26, 0, 0.12, 0, 4, 2},
};

// Leaves of a peony divide into three stalked parts, each cut into lance lobes.
void addPeonyLeaf(Brush& b, const V3& at, double q) {
  const V3 tip = at + polar(q, 1, 0.6).normalized() * 0.09;
  b.stem(at, tip, 0.0045, 0.0035, b.base.lerp(Colour("#9a4a44"), 0.3), {.cols = 4});
  for (const double s : {-0.85, 0.0, 0.85})
    for (const double e : {-0.42, 0.0, 0.42}) {
      if (s != 0 && e == 0) continue;
      const double pitch = 0.05 + 0.15 * b.random();
      addRay(b, tip + polar(q + s, 0.02), q + s + e, 0.145 * (e != 0 ? 0.85 : 1), pitch, 0.021,
             b.varied(b.base, 0.3), {.rows = 5, .cols = 2, .arch = 0.02, .fold = 0.3});
    }
}

void doubleFlowers(Brush& b) {
  const std::string_view f = b.form;
  const Double& d = *std::ranges::find(doubles, f, &Double::form);
  const bool is_rose = f == "rose", is_peony = f == "peony";
  const int count = is_peony ? b.count + 1 : b.count, leaves = is_peony ? 7 : 8;
  const Colour green = b.base.lerp(Colour("#8aa556"), 0.35);
  for (int i = 0; i < count; i++) {
    const double a = b.phase + golden * i, r = sqrt((i + 0.2) / count), h = (i ? 0.66 + 0.3 * b.rng() : 1) * 0.92;
    const auto path = [&](double t) { return polar(a + 0.12 * sin(5 * t + i), r * (0.12 + 0.3 * t), h * t); };
    b.sweep(path, [&](double t) { return (is_rose ? 0.0085 : 0.0075) * (1.1 - 0.4 * t); },
            is_rose ? b.base.lerp(Colour("#7a5a3a"), 0.35) : b.base, {.rows = 8, .cols = 6, .tile = 3});
    for (int k = 0; is_rose && k < 9; k++)
      addNeedle(b, path(0.1 + 0.09 * k), polar(k * golden, 1, -0.3).normalized(), 0.018, 0.009, Colour("#8c4a36"));
    for (int k = 0; k < leaves; k++) {
      const double t = 0.14 + 0.72 * k / leaves, q = a + (f == "dahlia" ? k * PI * 0.5 + k / 2 : k * golden);
      const V3 at = path(t);
      if (is_rose)
        addPinnate(b, at, q, 0.15 * (1 - 0.3 * t), 0.55, 2, 0.092, 0.029, b.varied(b.base, 0.3),
                   {.sag = 0.35, .rows = 6, .power = 0.55, .splay = 1.15});
      else if (is_peony) addPeonyLeaf(b, at, q);
      else addPinnate(b, at, q, 0.13, 0.5, 1, 0.105, 0.03, b.base, {.sag = 0.3, .rows = 7, .power = 0.7});
    }
    const V3 lean = polar(a, 0.16 + 0.3 * r, 1).normalized(), top = path(1);
    const double size = d.radius * (i ? 0.82 + 0.2 * b.rng() : 1);
    // A green calyx joins the stem to the bloom.
    b.bead(top + lean * 0.004, size * 0.15, size * 0.17, green, {.axis = lean, .rows = 5, .cols = 8});
    addCorolla(b, top + lean * (size * 0.03), size * (is_rose ? 0.62 : 0.5), green,
               {.axis = lean, .cup = is_rose ? -0.35 : 0.1, .width = 0.24, .round = 2, .throat = green, .rows = 3,
                .cols = 2});
    addCorolla(b, top + lean * (size * 0.1), size, b.varied(b.accent, 0.3),
               {.axis = lean, .petals = d.petals, .layers = d.layers, .cup = d.cup, .width = d.width, .round = d.round,
                .waist = 0.55, .throat = b.accent * (is_rose ? 0.55 : 0.7), .curl = d.curl, .rows = d.rows,
                .cols = d.cols, .inner = d.inner, .ruffle = d.ruffle, .dome = d.dome, .bowl = d.bowl, .spin = a});
  }
}

// Tulip. Six smooth petals form a closed cup directly on the thick stem.
void tulip(Brush& b) {
  const Colour green = b.base.lerp(Colour("#9db58d"), 0.3), yellow("#f6d36a");
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + golden * i, h = i ? 0.66 + 0.2 * b.rng() : 0.86;
    const V3 foot = polar(a, 0.27 * sqrt((i + 0.2) / b.count));
    const auto path = [&](double t) { return foot + polar(a, 0.09 * t * t, h * t); };
    b.sweep(path, 0.0088, green.lerp(Colour("#a9bf7a"), 0.3), {.rows = 6, .cols = 7, .tile = 3});
    for (int k = 0; k < 3; k++) {
      const double q = a + k * 2.2 + 0.3 * b.random(), length = (0.56 - 0.09 * k) * (0.9 + 0.2 * b.rng());
      const Colour tint = b.varied(green, 0.4);
      addRay(b, foot + upward * (0.03 * k), q, length, 2.1 - 0.4 * k, 0.045 - 0.006 * k, tint,
             {.rows = 9, .cols = 6, .arch = -0.05, .fold = 0.7, .twist = 0.3 * b.random(), .power = 0.5,
              .flare = -0.5, .ripple = 0.05});
    }
    const V3 at = path(1), axis = polar(a, 0.12, 1).normalized(), side = polar(a + PI / 2),
             front = side.cross(axis).normalized();
    const double size = 0.15 * (0.88 + 0.2 * b.rng());
    const Colour tint = b.varied(b.accent, 0.35);
    for (int k = 0; k < 6; k++)
      b.patch(8, 6, 2, [&](double u, double t) -> Brush::Dot {
        // Round shoulders that narrow to a soft point.
        const double x = 2 * u - 1, w = 0.78 * sqrt(max(0.0, 1 - pow(max(0.0, (t - 0.52) / 0.48), 2.2))) *
                                        min(1.0, 0.35 + 2.4 * t);
        const double s = k * tau / 6 + x * w;
        const double r = size * (k % 2 ? 0.37 : 0.4) * pow(sin(PI * min(1.0, 0.06 + 0.7 * t)), 0.62) *
                         (1 + 0.05 * (1 - x * x));
        return {at + axis * (size * (0.98 * t - 0.02 - 0.02 * x * x)) + side * (cos(s) * r) + front * (sin(s) * r),
                tint.lerp(yellow, 0.55 * clamp(1 - 7 * t)) * (0.92 + 0.18 * t - (abs(x) < 0.05 ? 0.08 : 0))};
      });
  }
}

// Lavender. Grey needle leaves form a mound below thin bare stalks, each with a short spike of packed whorls.
void lavender(Brush& b) {
  const Colour grey = b.base.lerp(Colour("#a5b39c"), 0.4), dark = b.accent.lerp(Colour("#5d4a9c"), 0.35),
               pale = b.accent.lerp(Colour("#a48be0"), 0.35);
  const int stalks = b.count + 10, needles = stalks * 9;
  for (int i = 0; i < needles; i++) {
    const double a = i * golden, r = sqrt((i + 0.5) / needles);
    const V3 at = polar(a, 0.2 * r, 0.02 + 0.28 * (1 - r * r) * b.rng());
    const double dir = a + 0.6 * b.random(), length = 0.19 * (0.75 + 0.5 * b.rng()),
                 pitch = 0.35 + 2.2 * (1 - r) + 0.4 * b.random();
    addRay(b, at, dir, length, pitch, 0.0068, b.varied(grey, 0.6),
           {.rows = 3, .cols = 1, .arch = 0.012, .fold = 0});
  }
  for (int i = 0; i < stalks; i++) {
    const double a = b.phase + i * golden, r = sqrt((i + 0.4) / stalks);
    const V3 dir = polar(a, 0.62 * r, 1).normalized(), foot = polar(a, 0.12 * r, 0.14);
    const V3 tip = foot + dir * ((0.86 - 0.2 * r) * (0.86 + 0.2 * b.rng()));
    b.stem(foot, tip, 0.0036, 0.0028, grey.lerp(b.base, 0.4), {.cols = 3});
    for (int k = 0; k < 6; k++) {
      const double t = k / 5.0, w = 0.0165 * (1 - 0.35 * t);
      const V3 at = tip + dir * (k ? -0.045 + 0.135 * t : -0.085);
      for (int j = 0; j < 5; j++) {
        const double q = j * tau / 5 + k * 0.6;
        b.bead(at + polar(q) * (w * 0.62), w * 0.5, w * 0.95, b.varied(j % 2 ? dark : pale, 0.4),
               {.axis = polar(q, 1, 0.75).normalized(), .rows = 3, .cols = 4});
      }
    }
  }
}

// Baccharis trimera. Slender stems with three thin, flat, interrupted wings and small whitish heads along their upper
// part.
void wingedStems(Brush& b) {
  constexpr int parts = 8;
  constexpr double along[] = {0, 0.12, 0.86, 1}, wide[] = {0.1, 0.8, 1, 0.12};
  const Colour green = b.base.lerp(Colour("#7fa050"), 0.3), pale = b.accent.lerp(white, 0.25);
  const int stems = b.count + 8;
  for (int i = 0; i < stems; i++) {
    const double d = b.phase + golden * i, u = sqrt((i + 0.4) / stems);
    const double reach = 0.12 * u + 0.34 * u * (0.7 + 0.5 * b.rng());
    const V3 foot = polar(d, 0.12 * u), tip = polar(d, reach, (0.97 - 0.3 * u) * (0.84 + 0.18 * b.rng()));
    const V3 axis = tip - foot;
    const Colour tint = b.varied(green, 0.4);
    b.stem(foot, tip, 0.0042, 0.0026, tint, {.cols = 4});
    for (int j = 0; j < parts; j++) {
      const V3 start = foot.lerp(tip, 0.05 + 0.93 * j / parts);
      const double w = b.width * 0.78 * (1 - 0.35 * (double(j) / parts));
      for (int k = 0; k < 3; k++) {
        const V3 out = polar(d + k * tau / 3 + 0.25 * j);
        // Each wing is one thin strip with a squared shoulder.
        b.patch(3, 1, 1, [&](double x, double, int row, int) -> Brush::Dot {
          return {start + axis * (0.92 / parts * along[row]) + out * (0.0025 + x * w * wide[row]),
                  tint * (0.85 + 0.35 * x)};
        });
      }
    }
    for (int j = 0; j < 15; j++) {
      const V3 q = polar(j * golden, 1, 0.5).normalized();
      b.bead(foot.lerp(tip, 0.56 + 0.44 * (j / 15.0)) + q * 0.0065, 0.0068, 0.0095, b.varied(pale),
             {.axis = q, .rows = 3, .cols = 5});
    }
  }
}

}  // namespace

Form bowerForm(const Row& nature) {
  const std::string_view f = nature.text("form");
  if (nature.is("kind", "climber")) return climbers;
  if (f == "grasstree") return grassTree;
  if (f == "saltbush") return saltbush;
  if (f == "desertPea") return desertPea;
  if (f == "emu") return emuBush;
  if (std::ranges::find(doubles, f, &Double::form) != std::end(doubles)) return doubleFlowers;
  if (f == "tulip") return tulip;
  if (f == "lavender") return lavender;
  return f == "trimera" ? wingedStems : nullptr;
}

}  // namespace treegen
