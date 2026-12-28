// Plants of the high Andes: frailejones and a bamboo. Ported from nature/paramo.js.
#include "nature/forms.hpp"

namespace treegen {

using std::abs, std::cos, std::min, std::pow, std::sin, std::sqrt;

namespace {

// Small yellow heads along the end of a stalk.
void addFlowerStalk(Brush& b, int i, const V3& centre, const Colour& stalk, const Colour& heart) {
  const double a = b.phase + i * golden + 0.17 * b.random(), reach = 0.165 + 0.207 * b.rng(),
               height = 0.451 + 0.186 * b.rng();
  const auto path = [&](double t) { return centre + upward * (height * t) + polar(a, reach * t * (1.36 - 0.36 * t)); };
  b.sweep(path, [](double t) { return 0.0055 - 0.0026 * t; }, stalk, {.rows = 9, .cols = 6});
  for (int j = 0; j < 6; j++) {
    const V3 from = path(1 - j * 0.058);
    const double dir = a + j * golden;
    const V3 end = from + upward * (0.035 + j * 0.008) + polar(dir, j ? 0.043 + b.rng() * 0.04 : 0);
    b.stem(from, end, 0.0032, 0.0023, stalk);
    const V3 facing = polar(dir, 0.8, 0.47 + 0.62 * b.rng()).normalized();
    const double radius = 0.022 + 0.008 * b.rng();
    b.bloom(end, radius, b.varied(b.accent), b.close ? 15 : 10, 1, 0.21,
            {.axis = facing, .heart = heart, .is_small = !b.close});
    b.bead(end + facing * (radius * 0.13), radius * 0.48, radius * 0.22, heart, {.axis = facing, .rows = 4, .cols = 8});
  }
}

// Espeletia keeps its old leaves down the stem. The overlapping skirt, the live rosette and the flowering axes are
// separate surfaces.
void frailejon(Brush& b) {
  const Colour stalk("#aaa589"), dry("#5a493d"), pale("#d3d5c7");
  const bool is_tall = b.form == "pycnophylla";
  V3 centre;
  centre.x = 0.035 * b.random();
  centre.y = (is_tall ? 1.164 : 0.376) + 0.035 * b.random();
  centre.z = 0.031 * b.random();
  b.sweep([&](double t) { return centre * t; }, [](double t) { return 0.073 + 0.023 * t; }, dry,
          {.rows = 10, .cols = 12});
  const int skirt = is_tall ? 343 : 195;
  for (int i = 0; i < skirt; i++) {
    const double t = 0.12 + 0.88 * i / skirt, a = b.phase + i * golden;
    const V3 start = centre * t + polar(a) * (0.056 + 0.022 * t);
    const double rise = -min(start.y, 0.087 + 0.148 * b.rng());
    const double length = 0.034 + 0.113 * b.rng() + 0.137 * pow(t, 9), wide = b.width * (0.47 + 0.62 * b.rng());
    const Colour c = b.varied(dry.lerp(stalk, 0.025 + 0.35 * b.rng()), 0.49);
    LeafStyle leaf{.rows = b.close ? 10 : 5, .cols = b.close ? 4 : 2, .arch = 0.007 + 0.049 * t * t * t, .fold = 0.43,
                   .power = 0.77, .ripple = 0.31};
    leaf.twist = b.random() * 0.62;
    leaf.curve = b.random() * 0.033;
    b.blade(start, a, length, rise, wide, c, leaf);
  }
  for (int i = 0; i < b.count; i++) {
    const double t = (i + 0.5) / b.count, a = b.phase + i * golden + 0.09 * b.random(),
                 tilt = 1.54 - t * 2.16 + 0.15 * b.random();
    const double length = (0.33 + 0.146 * sin(2.86 * t)) * (0.86 + 0.24 * b.rng());
    const Colour tint = b.base.lerp(pale, 0.06 + 0.54 * b.rng());
    const double wide = b.width * (0.72 + 0.53 * b.rng());
    LeafStyle leaf{.arch = 0.032 * t, .fold = 0.42, .power = 0.66, .flare = 0.63, .ripple = 0.053};
    leaf.twist = 0.39 * b.random();
    leaf.curve = 0.037 * b.random();
    leaf.paint = [](double, double x, const Colour& c) {
      return c * (1 + 0.2 * pow(abs(x), 5) + 0.15 * pow(cos(x * 13), 16));
    };
    b.blade(centre + upward * ((0.5 - t) * 0.073), a, length * cos(tilt), length * sin(tilt), wide, tint, leaf);
  }
  const int stems = 4 + int(2 * b.rng());
  for (int i = 0; i < stems; i++) addFlowerStalk(b, i, centre, stalk, Colour("#593414"));
}

// Chusquea tessellata forms a thicket of fine canes. The lower internodes are bare, and short, stiff leaves stand in
// fans at the upper nodes.
void paramoBamboo(Brush& b) {
  const Colour straw("#9b774c"), spike("#553a28"), fresh = b.base.lerp(Colour("#5f8a3a"), 0.55);
  for (int i = 0; i < b.count; i++) {
    const double edge = sqrt(double(i) / b.count), a = b.phase + i * golden;
    const V3 foot = polar(a, 0.191 * edge);
    const double h = 0.96 + b.random() * 0.14 - edge * 0.317, reach = (0.07 + b.rng() * 0.12) * edge;
    const auto path = [&](double t) {
      return foot + upward * (h * t) + polar(a, reach * pow(t, 1.32)) + polar(a + 1.57, 0.024 * sin(6 * t));
    };
    const Colour tint = b.varied(straw.lerp(b.base, 0.1 + 0.52 * b.rng()));
    const double r = b.width * (0.88 + 0.34 * b.rng());
    constexpr int nodes = 10;
    b.sweep(path, [&](double t) { return r * (1 - 0.52 * t); }, tint, {.rows = nodes * 2, .cols = b.close ? 8 : 5});
    for (int j = 1; j <= nodes; j++) {
      const double t = double(j) / nodes;
      const V3 start = path(t);
      if (j < nodes) b.stem(start, path(t + 0.009), r * (1.37 - 0.6 * t), r, straw * 1.24, {.cols = 5});
      if (j < 2 || (j < 5 && b.rng() < 0.18)) continue;
      const double dir = a + j * golden + 0.26 * b.random(), rise = 0.063 + 0.088 * b.rng();
      const V3 end = start + upward * rise + polar(dir, 0.022 + 0.04 * b.rng());
      b.stem(start, end, r * 0.65, 0.0016, tint, {.cols = 4});
      const Colour green = b.varied(fresh.lerp(b.accent, 0.4 * b.rng()));
      for (int k = 0; k < 8; k++) {
        const double side = dir + (k % 2 ? 1 : -1) * (0.3 + b.rng() * 0.8), length = 0.016 + 0.026 * b.rng();
        const bool is_old = b.rng() < (k < 2 ? 0.45 : 0.06);
        const double lift = (is_old ? 0.03 : 0.112) + 0.05 * b.rng(), wide = 0.0036 + b.rng() * 0.0028;
        LeafStyle leaf{.rows = b.close ? 7 : 4, .cols = b.close ? 4 : 2, .arch = 0.011, .fold = 0.34, .power = 0.8};
        leaf.curve = 0.014 * b.random();
        leaf.twist = 0.28 * b.random();
        b.blade(start.lerp(end, 0.16 + 0.114 * k), side, length, lift, wide, is_old ? straw : green, leaf);
      }
    }
    if (i % 5 != 2) continue;
    // A minority of the culms carry a narrow, dark terminal panicle.
    const V3 tip = path(1), axis = polar(a, 0.028 + 0.061 * edge, 0.155);
    b.stem(tip, tip + axis, 0.0025, 0.0004, spike);
    for (int k = 0; k < 23; k++) {
      const double t = 0.17 + k * 0.035;
      b.blade(tip + axis * t, a + k * golden, 0.018 * (1 - t), 0.022, 0.0029, b.varied(spike),
              {.rows = 3, .cols = 2, .fold = 0.6});
    }
  }
}

}  // namespace

Form paramoForm(const Row& nature) {
  const std::string_view f = nature.text("form");
  return f == "chusquea" ? paramoBamboo : f == "espeletia" || f == "pycnophylla" ? frailejon : nullptr;
}

}  // namespace treegen
