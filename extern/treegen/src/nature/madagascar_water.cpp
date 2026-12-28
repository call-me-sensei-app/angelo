// Water plants of Madagascar: the lace plant, a reed and an umbrella sedge. Ported from nature/madagascar-water.js.
#include "nature/forms.hpp"

namespace treegen {

using std::max, std::pow, std::sin;

namespace {

// Cross veins and longitudinal ribs follow the same curved surface. The windows between them are empty space.
void lacePlant(Brush& b) {
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + golden * i, q = double(i) / b.count;
    const V3 foot = polar(a, 0.19 * q, 0.161 + 0.127 * b.random()), side = polar(a + PI / 2);
    b.stem({}, foot, 0.011, 0.006, b.base);
    const double reach = 0.19 + 0.55 * q, rise = 0.815 - 0.71 * q + 0.124 * b.random();
    const auto surface = [&](double x, double t) {
      const double w = b.width * (0.015 + pow(max(0.0, sin(PI * t)), 0.762));
      return foot + polar(a, reach * t, rise * t + 0.201 * sin(PI * t)) + side * (x * w) +
             upward * (w * (x * x * 0.29 + 0.18 * x * sin(7 * t)));
    };
    for (int k = -5; k <= 5; k++)
      b.patch(26, 1, 1, [&](double u, double t) -> Brush::Dot {
        return {surface(0.2 * k + (k ? 0.014 : 0.039) * (2 * u - 1), t), k ? b.base : b.accent};
      });
    for (int k = 1; k < 22; k++)
      b.patch(1, 10, 1, [&](double u, double t) -> Brush::Dot {
        return {surface(2 * u - 1, k / 22.0 + 0.0047 * (t - 0.5)), b.base};
      });
  }
}

// An umbrella of leaves with small spikes between them.
void addUmbrella(Brush& b, const V3& at, double a) {
  for (int j = 0; j < 17; j++) {
    const double dir = a + golden * j, length = b.width * (0.841 + 0.2 * b.random());
    b.blade(at, dir, length, 0.038 + 0.097 * b.random(), 0.012, b.base,
            {.arch = 0.04, .power = 0.664, .flare = -0.876});
    if (j % 2) continue;
    const V3 tip = at + polar(dir, 0.059, 0.053 + 0.021 * b.random());
    b.stem(at, tip, 0.002, 0.002, b.base);
    for (int s = 0; s < 4; s++)
      b.bead(tip + polar(s * golden) * 0.008, 0.0038, 0.014, b.accent,
             {.axis = polar(s * golden, 1, 0.92).normalized(), .rows = 3, .cols = 4});
  }
}

// Leaves in two rows along the stalk of a reed, and a plume.
void dressReed(Brush& b, const V3& root, const V3& end, double a) {
  for (int j = 0; j < 9; j++) {
    const double dir = a + j * PI + 0.366 * b.random();
    b.blade(root.lerp(end, 0.152 + j * 0.084), dir, b.width * (1 - 0.041 * j), 0.018 + j * 0.014, 0.021, b.base,
            {.arch = 0.072, .twist = 0.48 * b.random(), .flare = -0.628});
  }
  const auto path = [&](double t) { return end + polar(a, t * t * 0.123, t * 0.178); };
  b.sweep(path, [](double t) { return 0.003 * (1 - t); }, b.accent, {.rows = 9, .cols = 4});
  for (int j = 0; j < 34; j++) {
    const double q = j / 34.0;
    b.blade(path(q), a + j * golden, 0.061 * (1 - 0.57 * q), 0.058, 0.009, b.accent,
            {.rows = 5, .cols = 2, .arch = 0.018, .twist = 1.71 * b.random(), .flare = 0.35});
  }
}

void banks(Brush& b) {
  const bool is_reed = b.form == "mauritianus";
  for (int i = 0; i < b.count; i++) {
    const double q = double(i) / b.count, a = b.phase + golden * i;
    const V3 root = polar(a, q * (is_reed ? 0.521 : 0.196));
    const V3 end = root + polar(a, q * (is_reed ? 0.152 : 0.298), 0.942 - 0.41 * q + 0.071 * b.random());
    b.stem(root, end, is_reed ? 0.009 : 0.006, is_reed ? 0.005 : 0.004, b.base);
    if (is_reed) dressReed(b, root, end, a);
    else addUmbrella(b, end, a);
  }
}

}  // namespace

Form madagascarWaterForm(const Row& nature) {
  const std::string_view f = nature.text("form");
  if (f == "lacePlant") return lacePlant;
  return f == "mauritianus" || f == "umbrellaSedge" ? banks : nullptr;
}

}  // namespace treegen
