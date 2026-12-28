// What only single wild flowers have: the marks on their petals and leaves, and flowers and heads that no plan can
// describe. Ported from plants/wild-plans.js.
#include <stdexcept>

#include "plants/wild_plan.hpp"

namespace treegen {

using std::abs, std::cos, std::max, std::min, std::pow, std::sin, std::sqrt;

namespace {

const Colour silver("#b7c8b4"), wine("#7d1240"), blush("#ffe3ee"), cream("#d9e3a4"), lemon("#eff0a0"),
    rose("#d0508e"), gold("#ffcc4a"), soot("#1d1220"), violet_ink("#8c74b8"), slate("#4d5fd2"), white("#ffffff"),
    scarlet("#d8261c"), leafy("#9fb76a");

// ---------------------------------------------------------------------------------------------------------- shades

// The middle of a flower in another colour.
Shade eye(std::string_view hex, double reach, double soft = 0.12) {
  return [colour = Colour(hex), reach, soft](Colour& c, double t, double, double) {
    c = c.lerp(colour, clamp((reach + soft - t) / soft));
  };
}

// Thin lines that radiate within a petal.
Shade pencil(std::string_view hex, double strength) {
  return [colour = Colour(hex), strength](Colour& c, double t, double x, double) {
    if (t < 0.92 && abs(sin(2 * PI * x + PI / 2)) > 0.9) c = c.lerp(colour, strength);
  };
}

// Irregular soft patches on a leaf.
Shade mottle(std::string_view hex, double strength, double scale = 260) {
  return [colour = Colour(hex), strength, scale](Colour& c, double t, double x, double y) {
    const double u = x * 3.1 + 1.7, v = (y ? y : t) * scale / 26;
    const double n = sin(u * 2.3 + 1.9 * sin(v * 1.3)) + sin(v * 1.7 + 2.1 * sin(u * 1.9));
    if (n > 0.35) c = c.lerp(colour, strength * min(1.0, (n - 0.35) * 2));
  };
}

// Fleshy leaves, some of them with a red edge.
Shade sedum(std::optional<Colour> edge) {
  return [edge](Colour& c, double, double x, double) {
    if (abs(x) < 0.05) c *= 1.1;
    if (edge && abs(x) > 0.9) c = c.lerp(*edge, 0.6);
  };
}

void blotch(Colour& c, double t, double x, double) {
  if (t < 0.24 - 0.05 * x * x) c = c.lerp(soot, 0.92);
}

void glow(Colour& c, double, double, double) { c *= 1.5; }

void picotee(Colour& c, double t, double x, double) {
  c = c.lerp(slate, 0.1 + 0.65 * max(0.0, (max(abs(x), t * 1.05) - 0.62) / 0.4));
}

void saffron(Colour& c, double t, double x, double) {
  c = c.lerp(white, 0.5 * max(0.0, 1 - 2.4 * t));
  if (abs(x) < 0.06) c = c.lerp(white, 0.2);
}

// A pale chevron across the middle of every leaflet of a clover.
void chevron(Colour& c, double t, double x, double) {
  if (abs(t - 0.52 + 0.22 * abs(x)) < 0.07) c = c.lerp(cream, 0.45);
}

struct NamedShade {
  std::string_view species, path;
  Shade shade;
};

const std::vector<NamedShade>& shades() {
  static const std::vector<NamedShade> all = {
      {"Crown Anemone", "flower.petals.0.shade", eye("#fbe3df", 0.13, 0.12)},
      {"Drumstick Primrose", "flower.petals.0.shade", eye("#fff0a0", 0.05, 0.3)},
      {"Swan River Daisy", "flower.petals.0.shade", eye("#f5f0ff", 0.16, 0.16)},
      {"Primrose", "flower.petals.0.shade", eye("#f2c02c", 0.2, 0.14)},
      {"Pink Wood Sorrel", "flower.petals.0.shade", eye("#c8568f", 0.1, 0.35)},
      {"Madagascar Periwinkle", "flower.petals.0.shade", eye("#b81854", 0.1, 0.14)},
      {"Gentiana sedifolia", "flower.petals.0.shade", eye("#fbf3a2", 0.12, 0.3)},
      {"Gentiana sedifolia", "flower.petals.1.shade", eye("#fbf3a2", 0.2, 0.3)},
      {"Prairie Phlox", "flower.petals.0.shade", eye("#a83c8e", 0.12, 0.2)},
      {"Marsh Mallow", "flower.petals.0.shade", eye("#d98fb4", 0.04, 0.3)},
      {"California Poppy", "flower.petals.0.shade", eye("#ff6d00", 0.18, 0.3)},
      {"California Poppy", "flower.petals.1.shade", eye("#ff6d00", 0.18, 0.3)},
      {"Musk Mallow", "flower.petals.0.shade", pencil("#c9508f", 0.4)},
      {"Common Mallow", "flower.petals.0.shade", pencil("#6d1159", 0.6)},
      {"Meadow Cranesbill", "flower.petals.0.shade", pencil("#e6dcff", 0.4)},
      {"Trout Lily", "basal.leaf.shade", mottle("#6e4a38", 0.75)},
      {"Sharp-lobed Hepatica", "basal.leaf.shade", mottle("#38452c", 0.45, 700)},
      {"Virginia Waterleaf", "basal.leaf.leaflet.shade", mottle("#a9bd90", 0.4, 330)},
      {"Sedum 'Herbstfreude' (Autumn Joy)", "leaves.0.leaf.shade", sedum({})},
      {"Sedum 'Matrona'", "leaves.0.leaf.shade", sedum(Colour("#9a5a6c"))},
      {"Common Poppy", "flower.petals.0.shade", blotch},
      {"Common Poppy", "flower.petals.1.shade", blotch},
      {"Globeflower", "flower.petals.0.shade", glow},
      {"Globeflower", "flower.petals.1.shade", glow},
      {"Larkspur 'Frosted Sky'", "flower.petals.0.shade", picotee},
      {"Larkspur 'Frosted Sky'", "flower.petals.1.shade", picotee},
      {"Meadow Saffron", "flower.petals.0.shade", saffron},
      {"Meadow Saffron", "flower.petals.1.shade", saffron},
      {"Red Clover", "basal.leaf.leaflet.shade", chevron},
      {"Red Clover", "leaves.0.leaf.leaflet.shade", chevron},
      {"Red Clover", "leaves.1.leaf.leaflet.shade", chevron},
      // A silver band between a dark centre and a dark rim.
      {"Cretan Sowbread", "basal.leaf.shade",
       [](Colour& c, double t, double, double) {
         if (t > 0.42 && t < 0.86) c = c.lerp(silver, 0.5);
       }},
      {"Japanese Gentian", "flower.tubeShade",
       [](Colour& c, double t, double, double side) {
         if (int(side) % 2) c *= 0.8;
         c *= 0.72 + 0.4 * t;
       }},
      // A dark ring and a dotted eye.
      {"Chinese Pink", "flower.petals.0.shade",
       [](Colour& c, double t, double x, double) {
         if (t > 0.26 && t < 0.4 + 0.04 * cos(x * 9)) c = c.lerp(wine, 0.8);
         else if (t < 0.26) c = c.lerp(blush, 0.45);
       }},
      {"Madagascar Periwinkle", "leaves.0.leaf.shade",
       [](Colour& c, double, double x, double) {
         if (abs(x) < 0.1) c = c.lerp(cream, 0.4);
       }},
      {"Gentiana sedifolia", "flower.tubeShade",
       [](Colour& c, double t, double, double) { c = c.lerp(lemon, 0.4 + 0.3 * t); }},
      // Every lobe is half yellow and half red.
      {"Gentianella hirculus", "flower.petals.0.shade",
       [](Colour& c, double t, double x, double) {
         if (x < 0 && t > 0.12) c = c.lerp(scarlet, 0.85);
       }},
      {"Edelweiss", "flower.petals.0.shade",
       [](Colour& c, double t, double x, double) { c *= 0.93 + 0.07 * sin(40 * t + 23 * x); }},
      {"Golden Peruvian Lily", "flower.petals.1.shade",
       [](Colour& c, double t, double x, double) {
         if (t > 0.22 && t < 0.82 && sin(31 * t + 9 * x) > 0.1 && abs(sin(5.5 * x)) > 0.3) c = c.lerp(wine, 0.85);
       }},
      {"Spring Beauty", "flower.petals.0.shade",
       [](Colour& c, double t, double x, double) {
         if (t < 0.86 && abs(sin(2 * PI * x + 1.57)) > 0.9 && abs(x) > 0.1) c = c.lerp(rose, 0.5);
         if (t < 0.2) c = c.lerp(lemon, 0.6);
       }},
      {"Michigan Lily", "flower.petals.0.shade",
       [](Colour& c, double t, double x, double) {
         if (t < 0.32) c = c.lerp(gold, 0.5);
         if (t > 0.1 && t < 0.66 && sin(47 * t + 7 * x) * cos(13 * x + 21 * t) > 0.34) c = c.lerp(wine, 0.92);
       }},
      {"Common Milkweed", "leaves.0.leaf.shade",
       [](Colour& c, double, double x, double) {
         if (abs(x) < 0.05) c = c.lerp(cream, 0.25);
       }},
      {"Wild Geranium", "flower.petals.0.shade",
       [](Colour& c, double t, double x, double) {
         if (t < 0.75 && abs(sin(2 * PI * x + 1.57)) > 0.9) c = c.lerp(rose, 0.35);
         if (t < 0.2) c = c.lerp(blush, 0.6);
       }},
      {"Cylindrical Blazing Star", "flower.calyx.shade",
       [](Colour& c, double t, double, double side) { c *= 0.75 + 0.22 * (int(side + rounded(t * 6)) % 2); }},
      {"White Campion", "flower.calyx.shade",
       [](Colour& c, double, double, double side) {
         if (int(side) % 2) c *= 0.62;
       }},
      {"Bladder Campion", "flower.calyx.shade",
       [](Colour& c, double t, double, double side) {
         if (int(side) % 2) c *= 0.84;
         if (t > 0.4) c = c.lerp(blush, 0.3 * t);
       }},
      {"Fringe Cups", "flower.petals.0.shade",
       [](Colour& c, double t, double, double) { c = c.lerp(blush, 0.4 * t); }},
      {"Daisy", "flower.petals.0.shade",
       [](Colour& c, double t, double, double) {
         if (t > 0.86) c = c.lerp(rose, 0.22);
       }},
      {"Astrantia 'Buckland'", "flower.petals.0.shade",
       [](Colour& c, double t, double x, double) {
         c = c.lerp(white, 0.35);
         if (t > 0.7 || abs(x) < 0.05) c = c.lerp(leafy, 0.35);
       }},
      {"Wood Sorrel", "flower.petals.0.shade",
       [](Colour& c, double t, double x, double) {
         if (t < 0.16) c = c.lerp(gold, 0.6);
         else if (t < 0.88 && abs(sin(2 * PI * x + PI / 2)) > 0.9) c = c.lerp(violet_ink, 0.42);
       }},
      {"European Wild Ginger", "basal.leaf.shade",
       [](Colour& c, double t, double x, double y) {
         c *= 1.25;
         if (abs(sin(3.2 * std::atan2(x, y))) < 0.2 * (1.15 - t) + 0.04) c = c.lerp(cream, 0.34);
       }},
      {"Meadow Saffron", "flower.tubeShade",
       [](Colour& c, double t, double, double) { c = c.lerp(white, 0.75 - 0.35 * t); }},
      {"Herb Robert", "flower.petals.0.shade",
       [](Colour& c, double t, double x, double) {
         if (abs(abs(x) - 0.5) < 0.05 && t < 0.8) c = c.lerp(blush, 0.5);
       }},
      {"Meadow Saxifrage", "flower.petals.0.shade",
       [](Colour& c, double t, double, double) {
         if (t < 0.3) c = c.lerp(lemon, 0.5);
       }},
  };
  return all;
}

// --------------------------------------------------------------------------------------------------------- flowers

// The directions across a flower that faces sideways.
struct Facing {
  explicit Facing(const V3& axis) : side(axis.cross(up).normalized()), top(side.cross(axis).normalized()) {}
  V3 side, top;
  V3 at(double angle) const { return top * cos(angle) + side * sin(angle); }
};

// Two lips: a slim tube, a hooded upper lip and a broad notched lower one.
void lipped(WildPlant& w, const FlowerPlace& f) {
  constexpr double length = 1.15, narrow = 0.12, mouth = 0.2;
  const double r = f.r;
  const auto [side, top] = Facing(f.axis);
  const V3 end = w.organs.lathe(
      f.base, f.axis, {{0.4 * r, narrow * r}, {length * 0.75 * r, narrow * 1.15 * r}, {length * r, mouth * r}}, w.petal,
      {.sides = 7});
  w.organs.strip(
      end + top * (mouth * 0.5 * r), top, 0.42 * r, 0.2 * r, w.petal,
      {.axis = f.axis, .panel = 1, .shape = "oval", .pitch = 1.35, .droop = 0.5, .rows = 4, .cols = 4, .fold = -0.3});
  w.organs.strip(
      end + top * (-mouth * 0.4 * r), -top, 0.6 * r, 0.36 * r, w.petal,
      {.axis = f.axis, .panel = 1, .shape = "heart", .pitch = 0.75, .droop = 0.9, .rows = 4, .cols = 6, .notch = 0.2});
  for (const double s : {-1.0, 1.0})
    w.organs.strip(end + side * (s * mouth * 0.7 * r), side * s, 0.28 * r, 0.13 * r, w.petal,
                   {.axis = f.axis, .panel = 1, .shape = "oval", .pitch = 0.7, .droop = 0.6, .rows = 3, .cols = 2});
  for (const double s : {-1.0, 1.0}) {
    const V3 tip = end + f.axis * (0.55 * r) + top * (0.28 * r) + side * (0.05 * s * r);
    w.organs.curve({end, tip}, 0.02 * r, 0.015 * r, w.petal, {.sides = 3});
    w.organs.ball(tip, f.axis, 0.04 * r, 0.05 * r, Colour("#e8b04a"), 4, 2);
  }
}

// A pea flower: an upright banner over two wings that hide the keel.
void pea(WildPlant& w, const FlowerPlace& f) {
  const double r = f.r;
  const auto [side, top] = Facing(f.axis);
  const Colour pale = w.petal.lerp(Colour("#f3e6ff"), 0.35 + 0.3 * w.random());
  w.organs.strip(f.base + f.axis * (0.16 * r), top, 0.78 * r, 0.45 * 0.8 * r, pale,
                 {.axis = f.axis, .panel = 1, .shape = "oval", .pitch = 1.05, .droop = 0.9, .rows = 3, .fold = -0.3});
  for (const double s : {-1.0, 1.0})
    w.organs.strip(f.base + side * (0.05 * s * r), f.axis, 0.92 * r, 0.24 * r, w.petal,
                   {.axis = side * s, .panel = 1, .shape = "oval", .pitch = 0.28, .droop = 0.55, .rows = 4});
}

void columbine(WildPlant& w, const FlowerPlace& f) {
  const Colour yellow("#ffd95e");
  const double r = f.r;
  for (int i = 0; i < 5; i++) {
    const V3 d = f.around(f.spin + i * 2 * PI / 5), e = f.around(f.spin + (i + 0.5) * 2 * PI / 5);
    const V3 mouth = f.base + d * (0.2 * r) + f.axis * (0.15 * r);
    const V3 tip = mouth + f.axis * (-1.25 * r) + d * (0.1 * r);
    w.organs.curve({mouth, mouth.lerp(tip, 0.55) + d * (0.05 * r), tip}, 0.15 * r, 0.035 * r, w.petal,
                   {.sides = 6, .steps = 4});
    w.organs.ball(tip, f.axis, 0.055 * r, 0.055 * r, w.petal, 5, 3);
    w.organs.strip(mouth, d, 0.36 * r, 0.19 * r, yellow,
                   {.axis = f.axis, .panel = 1, .shape = "obovate", .pitch = 1.2, .droop = 0.3, .rows = 4});
    w.organs.strip(f.base + e * (0.16 * r), e, 0.72 * r * w.vary(0.1), 0.2 * r, w.petal,
                   {.axis = f.axis, .panel = 1, .shape = "oval", .pitch = 0.75, .droop = 0.4, .rows = 5});
  }
  for (int k = 0; k < 14; k++) {
    const V3 tip = f.base + f.axis * ((0.75 + 0.25 * (k % 3) * 0.6) * r) + f.around(k * 2.4) * (0.13 * r);
    w.organs.curve({f.base, tip}, 0.012 * r, 0.01 * r, yellow, {.sides = 3});
    w.organs.ball(tip, f.axis, 0.035 * r, 0.05 * r, yellow, 4, 2);
  }
}

// A cluster of small heads like buttons among the woolly bracts.
void edelweiss(WildPlant& w, const FlowerPlace& f) {
  const double r = f.r;
  for (int k = 0; k < 7; k++) {
    const V3 at = f.base + f.around(f.spin + k * 1.047) * (k ? 0.215 * r : 0) + f.axis * ((k ? 0.07 : 0.12) * r);
    w.organs.ball(at, f.axis, 0.115 * r, 0.11 * r, Colour("#e9e6c8"), 9, 4);
    for (int j = 0; j < 9; j++)
      w.organs.ball(at + f.around(j * 2.4) * (0.07 * r * sqrt(j / 8.0)) + f.axis * (0.1 * r), f.axis, 0.024 * r,
                    0.03 * r, Colour(j % 3 ? "#d9b93e" : "#8d7a35"), 4, 2);
  }
}

// A swollen tube whose beaked upper lip closes over the lower one.
void turtle(WildPlant& w, const FlowerPlace& f) {
  const double r = f.r;
  const V3 top = Facing(f.axis).top;
  const V3 end =
      w.organs.lathe(f.base, f.axis, {{0.1 * r, 0.14 * r}, {0.5 * r, 0.34 * r}, {1 * r, 0.42 * r}, {1.4 * r, 0.4 * r}},
                     w.petal, {.sides = 9});
  w.organs.strip(
      end + top * (0.38 * r) + f.axis * (-0.35 * r), top, 0.95 * r, 0.44 * r, w.petal,
      {.axis = f.axis, .panel = 1, .shape = "oval", .pitch = 1.75, .droop = -0.85, .rows = 6, .cols = 6, .fold = -0.5});
  w.organs.strip(end + top * (-0.34 * r) + f.axis * (-0.2 * r), -top, 0.72 * r, 0.4 * r, w.petal,
                 {.axis = f.axis,
                  .panel = 1,
                  .shape = "oval",
                  .pitch = 1.5,
                  .droop = 0.9,
                  .rows = 6,
                  .cols = 6,
                  .fold = -0.35,
                  .notch = 0.12});
  w.organs.ball(end, f.axis, 0.3 * r, 0.06 * r, Colour("#8d8a4c"), 8, 3);
}

// The inflated tube of a penstemon, with two short lobes above and three below.
void trumpet(WildPlant& w, const FlowerPlace& f) {
  const double r = f.r;
  const Facing facing(f.axis);
  const Colour vein("#e6d3ea");
  const V3 end = w.organs.lathe(
      f.base, f.axis, {{0, 0.13 * r}, {0.45 * r, 0.17 * r}, {0.9 * r, 0.36 * r}, {1.5 * r, 0.42 * r}}, w.petal,
      {.sides = 9, .shade = [&](Colour& c, double t, double, double side) {
         if (int(side) % 3 == 0 && t > 0.4) c = c.lerp(vein, 0.5);
       }});
  for (const double angle : {0.55, -0.55, 2.2, PI, -2.2}) {
    const V3 d = facing.at(angle);
    const bool is_upper = abs(angle) < 1;
    w.organs.strip(
        end + d * (0.38 * r), d, (is_upper ? 0.34 : 0.42) * r, 0.23 * r, w.petal,
        {.axis = f.axis, .panel = 1, .shape = "round", .pitch = is_upper ? 1.1 : 0.75, .droop = 0.7, .rows = 4});
  }
}

// Three veined falls with a yellow signal, three upright standards and three styles.
void iris(WildPlant& w, const FlowerPlace& f) {
  const Colour signal("#ffd23c"), pale("#f1eaff"), dark = w.petal * 0.42;
  const double r = f.r;
  w.organs.lathe(f.base, f.axis, {{-0.3 * r, 0.05 * r}, {-0.1 * r, 0.09 * r}, {0.05 * r, 0.06 * r}}, Colour("#6d8a58"),
                 {.sides = 6});
  for (int i = 0; i < 3; i++) {
    const double a = f.spin + i * 2 * PI / 3;
    const V3 d = f.around(a), e = f.around(a + PI / 3);
    w.organs.strip(f.base, d, 1.12 * r, 0.33 * r, w.petal,
                   {.axis = f.axis, .panel = 1, .shape = "wedge", .pitch = 0.75, .droop = 1.75, .rows = 11, .cols = 8,
                    .fold = 0.1, .ripple = 0.05, .shade = [&](Colour& c, double t, double x, double) {
                      if (t < 0.2) c = c.lerp(dark, 0.4);
                      const double mark = max(0.0, 1 - std::hypot((t - 0.36) / 0.17, x / 0.5));
                      if (abs(x) > 0.05 && int(rounded((x + 1) * 4)) % 2)
                        c = c.lerp(t < 0.62 ? pale : dark, t < 0.62 ? 0.32 : 0.35);
                      c = c.lerp(signal, min(1.0, 1.7 * mark));
                    }});
    w.organs.strip(f.base, e, 0.86 * r, 0.17 * r, w.petal,
                   {.axis = f.axis,
                    .panel = 1,
                    .shape = "obovate",
                    .pitch = 1.3,
                    .droop = 0.3,
                    .rows = 6,
                    .cols = 4,
                    .fold = 0.25});
    w.organs.strip(f.base + f.axis * (0.03 * r), d, 0.58 * r, 0.12 * r, w.petal.lerp(pale, 0.35),
                   {.axis = f.axis,
                    .panel = 1,
                    .shape = "strap",
                    .pitch = 0.9,
                    .droop = 0.75,
                    .rows = 6,
                    .cols = 4,
                    .fold = -0.4});
  }
}

// The golden stamens of a water lily.
void waterLily(WildPlant& w, const FlowerPlace& f) {
  const double r = f.r;
  for (int k = 0; k < 44; k++) {
    const V3 d = f.around(k * 2.4);
    w.organs.strip(f.base + d * ((0.05 + 0.15 * sqrt(k / 44.0)) * r), d, (0.2 + 0.12 * k / 44) * r, 0.018 * r,
                   Colour("#ffc81c"),
                   {.axis = f.axis,
                    .panel = 1,
                    .shape = "strap",
                    .pitch = 1.3 - 0.5 * k / 44,
                    .droop = -0.5,
                    .rows = 3,
                    .cols = 1});
  }
  w.organs.ball(f.base + f.axis * (0.05 * r), f.axis, 0.09 * r, 0.06 * r, Colour("#f0b814"), 9, 4);
}

// Loose florets with lobes like stars and long forked styles.
void florets(WildPlant& w, const FlowerPlace& f) {
  const double r = f.r;
  const V3 top = f.base + f.axis * (1.42 * r);
  for (int k = 0; k < 13; k++) {
    const V3 d = f.around(k * 2.4);
    const double q = 0.3 * sqrt(k / 13.0);
    const V3 mouth = top + d * ((q * 1.7 + 0.05) * r) + f.axis * (0.55 * r * w.vary(0.3));
    const V3 out = (d * (q * 2.2) + f.axis).normalized();
    w.organs.curve({top + d * (q * r), mouth}, 0.05 * r, 0.08 * r, w.petal, {.sides = 4});
    const Frame ring(out);
    for (int j = 0; j < 5; j++)
      w.organs.strip(mouth, ring(j * 1.257), 0.3 * r, 0.05 * r, w.petal,
                     {.axis = out, .panel = 1, .shape = "lance", .pitch = 0.5, .droop = 0.9, .rows = 2, .cols = 1});
    w.organs.curve({mouth, mouth + out * (0.6 * r) + d * (0.12 * r)}, 0.022 * r, 0.012 * r, w.petal * 1.3,
                   {.sides = 3});
  }
}

// A violet faces sideways: two raised petals, two at the sides, a veined lip and a blunt spur behind.
void violet(WildPlant& w, const FlowerPlace& f, const Colour& spur) {
  const double r = f.r;
  const Facing facing(f.axis);
  const Colour ink("#2c1650"), pale("#f2ecff");
  constexpr double angles[] = {0.42, -0.42, 1.75, -1.75, PI};
  for (int k = 0; k < 5; k++) {
    const V3 d = facing.at(angles[k]);
    const bool is_lip = k == 4;
    w.organs.strip(f.base + d * (0.05 * r), d, (is_lip ? 1.08 : k < 2 ? 0.98 : 0.92) * r, (is_lip ? 0.36 : 0.27) * r,
                   w.petal,
                   {.axis = f.axis, .panel = 1, .shape = "obovate", .pitch = k < 2 ? 0.25 : 0.42,
                    .droop = k < 2 ? 0.5 : 0.35, .rows = 8, .cols = is_lip ? 8 : 4, .fold = 0.06,
                    .shade = [&](Colour& c, double t, double x, double) {
                      if (k > 1 && t < 0.42) c = c.lerp(pale, 0.75 * (1 - t / 0.42));
                      if (is_lip && t > 0.12 && t < 0.62 && int(rounded((x + 1) * 4)) % 2) c = c.lerp(ink, 0.75);
                    }});
  }
  w.organs.curve({f.base + f.axis * (0.02 * r), f.base + f.axis * (-0.34 * r),
                  f.base + f.axis * (-0.66 * r) + facing.top * (0.14 * r)},
                 0.12 * r, 0.1 * r, spur, {.sides = 6, .steps = 4});
  w.organs.ball(f.base + f.axis * (0.06 * r), f.axis, 0.07 * r, 0.07 * r, Colour("#f5a52c"), 5, 3);
  for (int k = 0; k < 5; k++)
    w.organs.strip(f.base + f.axis * (-0.1 * r), f.around(k * 1.257), 0.36 * r, 0.09 * r, w.green,
                   {.axis = f.axis, .pitch = 0.3, .droop = 0.2, .rows = 3, .cols = 1});
}

// The hanging bell of a foxglove with a pale, spotted lower lip.
void bell(WildPlant& w, const FlowerPlace& f) {
  const double r = f.r;
  const Facing facing(f.axis);
  const Colour pale("#fbe9f5"), dark("#5a1246");
  const V3 end = w.organs.lathe(
      f.base, f.axis,
      {{0, 0.16 * r}, {0.25 * r, 0.27 * r}, {0.7 * r, 0.33 * r}, {1.35 * r, 0.44 * r}, {1.75 * r, 0.52 * r}}, w.petal,
      {.sides = 12, .shade = [&](Colour& c, double t, double, double) { c = c.lerp(pale, 0.35 * square(1 - t)); }});
  for (const double angle : {0.0, 1.5, -1.5, 2.45, -2.45, PI}) {
    const bool is_low = abs(angle) > 2.9;
    const V3 d = facing.at(angle);
    w.organs.strip(end + d * (0.47 * r), d, (is_low ? 0.42 : 0.22) * r, 0.32 * r,
                   is_low ? w.petal.lerp(pale, 0.5) : w.petal,
                   {.axis = f.axis, .panel = 1, .shape = "round", .pitch = 1.05, .droop = 0.75, .rows = 4, .cols = 4});
  }
  for (int k = 0; k < 9; k++)
    w.organs.ball(end + facing.top * (-0.37 * r + 0.012 * r * (k % 3)) + f.axis * ((-0.12 - 0.13 * k) * r * 0.8) +
                      facing.side * ((k * 5 % 7 - 3) * 0.07 * r),
                  facing.top, 0.035 * r, 0.02 * r, dark, 5, 2);
}

// Hooked bracts around a burr, with a brush of purple florets.
void burr(WildPlant& w, const FlowerPlace& f) {
  const double r = f.r;
  const V3 centre = f.base + f.axis * (0.75 * r);
  w.organs.ball(centre, f.axis, 0.72 * r, 0.72 * r, w.green, 9, 6, 3);
  const Colour tip = w.green.lerp(Colour("#d9c08a"), 0.45);
  for (int k = 0; k < 44; k++) {
    const double y = 1 - 1.75 * (k + 0.5) / 44;
    const V3 d = (f.around(k * 2.4) * sqrt(1 - y * y) + f.axis * y).normalized();
    w.organs.strip(
        centre + d * (0.66 * r), d, 0.42 * r, 0.03 * r, tip,
        {.axis = abs(d.y) > 0.9 ? V3{1, 0, 0} : up, .shape = "linear", .pitch = 0, .droop = 0.8, .rows = 2, .cols = 1});
  }
  for (int k = 0; k < 16; k++) {
    const V3 d = f.around(k * 2.4);
    const double q = sqrt(k / 16.0);
    w.organs.strip(
        centre + f.axis * (0.6 * r) + d * (0.24 * r * q), d, 0.62 * r * w.vary(0.3), 0.05 * r, w.petal,
        {.axis = f.axis, .panel = 1, .shape = "strap", .pitch = 1.4 - 0.45 * q, .droop = 0.3, .rows = 2, .cols = 1});
  }
}

// A slim body with a long spur that curls down. Two broad lips flare at the mouth.
void corydalis(WildPlant& w, const FlowerPlace& f) {
  const double r = f.r;
  const V3 top = Facing(f.axis).top;
  const Colour soft = w.petal.lerp(white, 0.04), pale = w.petal.lerp(white, 0.5);
  const auto at = [&](double y, double x) { return f.base + f.axis * (y * r) + top * (x * r); };
  w.organs.curve({at(-1.02, -0.1), at(-1.08, 0.08), at(-0.8, 0.24), at(-0.1, 0.12), at(0.52, 0.02)}, 0.08 * r, 0.17 * r,
                 soft, {.sides = 5, .steps = 6, .end = w.petal.lerp(white, 0.3)});
  StripStyle lip{.axis = f.axis, .panel = 1, .shape = "ray", .pitch = 1.15, .droop = 1.6, .rows = 5, .cols = 4,
                 .fold = -0.16, .notch = 0.12,
                 .shade = [&](Colour& c, double t, double, double) { c = c.lerp(pale, 0.8 * max(0.0, 1 - 2 * t)); }};
  w.organs.strip(at(0.46, 0.08), top, 0.52 * r, 0.27 * r, w.petal, lip);
  lip.pitch = 1.1, lip.droop = 1.3, lip.notch = 0.16;
  w.organs.strip(at(0.46, -0.04), -top, 0.58 * r, 0.32 * r, w.petal, lip);
  w.organs.curve({at(0.48, 0.02), at(0.74, 0.01)}, 0.09 * r, 0.05 * r, pale, {.sides = 4});
}

// The flower of wild ginger: a short brownish urn, a dark throat and three pointed lobes.
void gingerBell(WildPlant& w, const FlowerPlace& f) {
  const double r = f.r;
  const Colour skin("#a27a5c");
  w.organs.lathe(f.base, f.axis, {{-0.1 * r, 0.12 * r}, {0.12 * r, 0.42 * r}, {0.5 * r, 0.5 * r}, {0.85 * r, 0.42 * r}},
                 skin, {.sides = 9});
  w.organs.lathe(f.base, f.axis, {{0.85 * r, 0.42 * r}, {0.6 * r, 0.02 * r}}, Colour("#35161a"), {.sides = 9});
  for (int k = 0; k < 3; k++) {
    const V3 d = f.around(f.spin + k * 2 * PI / 3);
    w.organs.strip(f.base + f.axis * (0.83 * r) + d * (0.33 * r), d, 0.85 * r, 0.4 * r, Colour("#8d4a50"),
                   {.axis = f.axis, .panel = 1, .shape = "tepal", .pitch = 0.75, .droop = 0.9, .rows = 5, .cols = 4,
                    .shade = [&](Colour& c, double t, double, double) { c = c.lerp(skin, 0.7 * t * t); }});
  }
}

// A floret of clover: a slim keeled tube with one narrow folded standard.
void cloverFloret(WildPlant& w, const FlowerPlace& f) {
  const double r = f.r;
  const Colour colour = w.petal.lerp(blush, 0.05 + 0.32 * w.random());
  const V3 end =
      w.organs.lathe(f.base, f.axis, {{0, 0.1 * r}, {0.62 * r, 0.12 * r}}, colour.lerp(white, 0.35), {.sides = 4});
  w.organs.strip(end, f.axis, 0.72 * r, 0.12 * r, colour,
                 {.axis = f.axis.cross({0.3, 1, 0.2}).normalized(), .panel = 1, .shape = "lance", .pitch = 0.12,
                  .droop = -0.3, .rows = 3, .fold = 0.6});
}

// A pincushion of florets on stalks.
void astrantia(WildPlant& w, const FlowerPlace& f) {
  const double r = f.r;
  for (int k = 0; k < 26; k++) {
    const double q = sqrt((k + 0.4) / 26);
    const V3 d = f.around(k * 2.4), tip = f.base + d * (0.5 * q * r) + f.axis * ((0.62 - 0.26 * q * q) * r);
    w.organs.curve({f.base, tip}, 0.012 * r, 0.014 * r, Colour("#e4d6cf"), {.sides = 3});
    w.organs.ball(tip, f.axis, 0.062 * r, 0.06 * r, k % 4 ? w.petal : Colour("#a34e6b"), 5, 3);
    if (w.random() > 0.3)
      w.organs.ball(tip + f.axis * (0.13 * r) + d * (0.05 * r), f.axis, 0.026 * r, 0.03 * r, Colour("#d88aa0"), 4, 2);
  }
}

void larkspur(WildPlant& w, const FlowerPlace& f) {
  const double r = f.r;
  w.organs.curve(
      {f.base, f.base + f.axis * (-0.6 * r) + up * (0.08 * r), f.base + f.axis * (-1.1 * r) + up * (0.24 * r)},
      0.09 * r, 0.03 * r, slate, {.sides = 5, .steps = 4});
}

// ----------------------------------------------------------------------------------------------------------- heads

// Upright bells at the tip and between the uppermost leaves.
void bells(WildPlant& w, const HeadPlace& h) {
  for (int k = 0; k < 6; k++) {
    const double b = h.angle + k * 2.4;
    const V3 d = ray(b), at = h.point(k < 3 ? 1 : 0.89) + d * 0.006;
    const V3 way = (d * (k ? 0.42 : 0.08) + h.axis).normalized();
    w.flower(at, way, b, h.size * (0.85 + 0.25 * w.random()), !w.in_bud && k != 4);
  }
}

void poppyBud(WildPlant& w, const HeadPlace& h) {
  const V3 top = h.point(1), d = ray(h.angle);
  const double length = 0.03 * h.size;
  const V3 crown = top + d * (length * 0.6) + up * length, end = top + d * (length * 1.2) + up * (length * 0.35);
  w.organs.curve({top, crown, end}, 0.0012, 0.0011, w.stem, {.steps = 7});
  w.organs.ball(end + up * (-0.009 * h.size), up, 0.0065 * h.size, 0.0115 * h.size, w.green, 8, 6);
}

// One continuous spathe: a fluted tube whose back runs on into the hood.
void pulpit(WildPlant& w, const HeadPlace& h) {
  const double size = h.size;
  const V3 base = h.point(1), f = ray(0.3 * sin(h.angle) + 0.6), s = -f.cross(up);
  if (w.in_seed) {
    for (int k = 0; k < 46; k++) {
      const V3 d = ray(k * 2.4);
      w.organs.ball(base + d * 0.012 + up * (0.001 * k), d, 0.0062, 0.0062, Colour("#c8402a"), 5, 3);
    }
    return;
  }
  const Colour pale("#b9cf86");
  const double tall = 0.07 * size, wide = 0.019 * size;
  // Its rim rolls outwards at the front and the sides.
  w.organs.grid(12, 24, 1, [&](double t, double u, int, int i) {
    const double a = 2 * PI * u, front = 0.5 - 0.5 * cos(a), lip = max(0.0, (t - 0.82) / 0.18);
    const double radius = wide * (0.5 + 0.5 * pow(t, 0.8) + 0.45 * lip * lip * front);
    const V3 place =
        base + up * (tall * t - 0.004 * size * pow(lip, 3) * front) + f * (-radius * cos(a)) + s * (radius * sin(a));
    return Organs::Corner{place, (i % 4 == 2 ? pale.lerp(w.petal, 0.55) : pale) * (0.85 + 0.2 * t), u, t};
  });
  // The hood rises from the back of the rim, then folds forward over the mouth to a point.
  constexpr int rows = 18;
  const double length = 0.135 * size, bend = w.in_bud ? 2.7 : 2.25;
  std::array<std::pair<double, double>, rows + 1> spine;
  spine[0] = {-wide, tall * 0.97};
  for (int j = 0; j < rows; j++) {
    const double e = bend * pow((j + 0.5) / rows, 0.95);
    const auto [x, y] = spine[size_t(j)];
    spine[size_t(j) + 1] = {x + sin(e) * length / rows, y + cos(e) * length / rows};
  }
  w.organs.grid(rows, 14, 1, [&](double t, double u, int j, int i) {
    const double e = bend * pow(t, 0.95), half = 1.75 * pow(1 - pow(t, 1.7), 0.9) + 0.02;
    const double rho = wide * (1 + 0.45 * sin(PI * min(1.0, 1.15 * t))), phi = (2 * u - 1) * half;
    const V3 inward = f * cos(e) + up * -sin(e);
    const auto [x, y] = spine[size_t(j)];
    const V3 place = base + f * x + up * y + s * (rho * sin(phi)) + inward * (rho * (1 - cos(phi)));
    return Organs::Corner{place, ((i % 2 ? w.petal : pale) * (0.85 + 0.2 * t)).lerp(w.petal, 0.4 + 0.6 * t), u, t};
  });
  // The club stands clear of the tube, under the hood.
  const Colour club("#c9cf86");
  const V3 crown = base + up * (1.26 * tall);
  w.organs.curve({base, base + up * (0.7 * tall), crown}, 0.0032 * size, 0.0046 * size, club, {.sides = 8, .steps = 5});
  w.organs.ball(crown, up, 0.0047 * size, 0.006 * size, club, 8, 4);
}

// Heavy, crowded umbels of milkweed droop on stout stalks from the upper leaves, while the leafy tip grows on.
void axillary(WildPlant& w, const HeadPlace& h) {
  for (int k = 0; k < 5; k++)
    w.stalked(h.point(0.955 - 0.07 * k), h.angle + 0.8 + k * 2.2, 0.05 + 0.007 * k,
              {.type = "umbel", .count = 72, .reach = 0.056, .low = -0.55, .pack = 0.95, .loose = 0.1, .sag = 0.3,
               .closed = k < 1 ? 0.4 : 0.06, .girth = 0.0008, .tilt = k < 1 ? 0.65 : 0.15},
              h.size);
}

// Meadowsweet: rising arms of different lengths, each with small dense clusters at different heights. The outer arms
// often stand above the middle.
void froth(WildPlant& w, const HeadPlace& h) {
  const Colour pale = w.stem.lerp(Colour("#c3c888"), 0.6);
  Random& random = w.random;
  constexpr int arms = 8;
  for (int k = 0; k < arms; k++) {
    const V3 node = h.point(1 - 0.115 * (double(k) / arms));
    const double b = h.angle + k * 2.4;
    const double length = (k ? 0.065 + 0.08 * random() : 0.05) * h.size, e = k ? 0.4 + 0.65 * random() : 1.45;
    const auto at = [&](double t) {
      return node + ray(b) * (length * cos(e) * t) + up * (length * sin(e) * pow(t, 1.3));
    };
    w.organs.curve({node, at(0.5), at(1)}, 0.0013, 0.0008, pale, {.sides = 4, .steps = 4});
    for (int j = 0; j < 4; j++) {
      const double c = b + j * 2.4, out = j ? (0.016 + 0.012 * random()) * h.size : 0;
      const V3 from = at(1 - 0.2 * j), hub = from + ray(c) * out + up * (0.55 * out);
      if (j) w.organs.curve({from, hub}, 0.0007, 0.0005, pale, {.sides = 3});
      const double ball = 0.0175 * h.size * w.vary(0.5);
      for (int m = 0; m < 11; m++) {
        const double y = 1 - 1.15 * (m + 0.5) / 11;
        const V3 d = ray(c + m * 2.4) * sqrt(1 - y * y) + up * y;
        const V3 place = hub + d * (ball * w.vary(0.35));
        const double grow = pow(h.size, 0.3) * w.vary(0.3);
        w.flower(place, (d + up * 0.7).normalized(), m, grow, !w.in_bud && random() > 0.08 + 0.35 * (j == 0));
      }
    }
  }
}

// A cone of flowers that carries the line of the arching stem beyond its last leaf.
void creamPlume(WildPlant& w, const HeadPlace& h) {
  const V3 foot = h.point(0.985), way = (h.axis * 0.8 + up * 0.75).normalized();
  const Frame around(way);
  const double length = 0.115 * h.size;
  const auto at = [&](double t) { return foot + way * (length * t) + up * (0.1 * length * t * t); };
  w.organs.curve({foot, at(0.5), at(1)}, 0.0017, 0.0007, w.green, {.sides = 5, .steps = 4});
  for (int k = 0; k < 20; k++) {
    const double t = 0.1 + 0.9 * k / 20, reach = 0.05 * h.size * (1 - 0.86 * t) * (0.8 + 0.4 * w.random());
    const V3 ring = around(h.angle + k * 2.4), node = at(t), tip = node + ring * reach + way * (reach * 0.75);
    w.organs.curve({node, tip}, 0.0007, 0.0004, w.green, {.sides = 3});
    const int n = int(max(2.0, rounded(11 * (1 - 0.72 * t))));
    for (int j = 0; j < n; j++) {
      const V3 out = (around(j * 2.4 + k) * 0.8 + ring * 0.5 + up * 0.3).normalized();
      const V3 spot = node.lerp(tip, 0.25 + 0.75 * (j + 1) / n) + out * 0.0045;
      const double grow = h.size * (0.85 + 0.3 * w.random());
      w.flower(spot, out, j, grow, !w.in_bud && w.random() > 0.06);
    }
  }
}

// Pinkish umbels with few flowers, on short stalks at the joints of the runner.
void pennywortUmbels(WildPlant& w, const HeadPlace& h) {
  for (const double t : {0.3, 0.62, 0.9}) {
    const V3 foot = h.point(t), d = ray(6.28 * w.random());
    const V3 top = foot + d * 0.01 + up * (0.026 + 0.012 * w.random());
    w.organs.curve({foot, foot.lerp(top, 0.5) + d * -0.002, top}, 0.0005, 0.0004, w.stem, {.sides = 3, .steps = 3});
    for (int k = 0; k < 5; k++)
      w.organs.ball(top + ray(k * 2.4) * (k ? 0.0026 : 0) + up * (k ? 0.0006 : 0.0024), up, 0.0019, 0.0016,
                    k == 3 ? w.green : Colour(k % 2 ? "#f1cdd2" : "#e3a3ae"), 5, 3);
  }
}

// A soft cylinder of silky hairs over tiny pink florets.
void hareTail(WildPlant& w, const HeadPlace& h) {
  const double length = 0.0098 * h.size, width = 0.0036 * h.size;
  const V3 centre = h.point(1) + h.axis * length;
  w.organs.ball(centre, h.axis, width, length, w.in_bud ? w.green : w.petal.lerp(white, 0.2), 6, 4);
  const Colour hair = w.petal.lerp(white, 0.68);
  const Frame around(h.axis);
  // Long soft teeth, brushed towards the tip, hide the florets.
  for (int k = 0; k < 56; k++) {
    const double y = 1 - 2 * (k + 0.5) / 56;
    const V3 d = around(k * 2.4 + h.angle);
    const V3 at = centre + h.axis * (length * y * 0.95) + d * (width * 0.85 * sqrt(1 - y * y * 0.9));
    const double reach = (0.0042 + 0.0028 * w.random()) * h.size;
    w.organs.strip(at, d, reach, 0.00065, hair * (0.82 + 0.3 * w.random()),
                   {.axis = h.axis,
                    .panel = 1,
                    .shape = "linear",
                    .pitch = 0.4 + 0.75 * max(0.0, y),
                    .droop = -0.45,
                    .rows = 2,
                    .cols = 1});
  }
}

void saffronHead(WildPlant& w, const HeadPlace& h) {
  w.flower(h.point(1), h.axis, h.angle, h.size, !w.in_bud && !(sin(h.angle * 7) > 0.86));
}

}  // namespace

const Shade& wildShade(std::string_view species, std::string_view path) {
  for (const NamedShade& entry : shades())
    if (entry.species == species && entry.path == path) return entry.shade;
  throw std::logic_error("No colours for " + std::string(path) + " of " + std::string(species));
}

FlowerDraw wildFlowerDraw(std::string_view species) {
  static constexpr std::pair<std::string_view, FlowerDraw> all[] = {
      {"Wild Columbine", columbine},
      {"Scarlet Sage", lipped},
      {"Large-leaved Lupine", pea},
      {"Edelweiss", edelweiss},
      {"White Turtlehead", turtle},
      {"Southern Blue Flag", iris},
      {"Fragrant White Water Lily", waterLily},
      {"Foxglove Beardtongue", trumpet},
      {"Cylindrical Blazing Star", florets},
      {"Sweet Violet", [](WildPlant& w, const FlowerPlace& f) { violet(w, f, w.petal); }},
      {"Common Dog-Violet", [](WildPlant& w, const FlowerPlace& f) { violet(w, f, Colour("#e9e2f2")); }},
      {"Foxglove", bell},
      {"Lesser Burdock", burr},
      {"Astrantia 'Buckland'", astrantia},
      {"Larkspur 'Frosted Sky'", larkspur},
      {"European Wild Ginger", gingerBell},
      {"Hollowroot", corydalis},
      {"Red Clover", cloverFloret},
  };
  for (const auto& [name, draw] : all)
    if (name == species) return draw;
  throw std::logic_error("No drawing of the flower of " + std::string(species));
}

HeadDraw wildHeadDraw(std::string_view species) {
  static constexpr std::pair<std::string_view, HeadDraw> all[] = {
      {"Japanese Gentian", bells},
      {"Common Poppy", poppyBud},
      {"Jack-in-the-pulpit", pulpit},
      {"False Solomon's Seal", creamPlume},
      {"Common Milkweed", axillary},
      {"Marsh Pennywort", pennywortUmbels},
      {"Meadowsweet", froth},
      {"Meadow Saffron", saffronHead},
      {"Hare's-Foot Clover", hareTail},
  };
  for (const auto& [name, draw] : all)
    if (name == species) return draw;
  throw std::logic_error("No drawing of the head of " + std::string(species));
}

}  // namespace treegen
