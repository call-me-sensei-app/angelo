// Bamboo and the red ti plant. Ported from nature/canopy.js, whose other tropical plants are in tropics.cpp and whose
// climbers are in bower.cpp.
#include "nature/forms.hpp"

namespace treegen {

using std::cos, std::max, std::min, std::pow, std::sin, std::sqrt;

namespace {

// A twig with blades on both sides.
void addSpray(Brush& b, const V3& at, double angle, double rise, double span, double radius, double leaf) {
  const V3 end = at + polar(angle, 1, rise) * span;
  b.stem(at, end, radius * 0.088, radius * 0.022, b.base, {.rows = 2, .cols = 3});
  const int blades = int(*b.p.blade_count);
  for (int q = 0; q < blades; q++) {
    const double t = (q + 1.0) / blades, length = leaf * (0.72 + 0.55 * b.rng());
    const double dir = angle + (q % 2 ? -1 : 1) * (1 - t * 0.72 + 0.24 * b.random());
    const double lift = length * (rise * 0.6 - 0.55 * t + 0.25 * b.random());
    const Colour tint = b.varied(b.accent);
    b.blade(at.lerp(end, t), dir, length, lift, length * 0.106, tint,
            {.rows = b.close ? 5 : 3, .cols = b.close ? 2 : 1, .arch = length * 0.22, .fold = 0.24,
             .curve = b.random() * length * 0.17});
  }
}

void bamboo(Brush& b) {
  const std::string_view f = b.form;
  const Recipe& p = b.p;
  const bool is_fountain = f == "fountain", is_belly = f == "belly", is_giant = f == "giant",
             is_striped = f == "striped";
  const int count = int(*p.stem_count), branches = int(*p.branch_count), twigs = int(*p.sub_branches);
  const double w = min(0.025, *p.stem_thickness / (2 * p.height));
  const double blade = is_giant ? 0.39 : is_fountain ? 0.092 : b.m.number("height") > 12 ? 0.193 : 0.158;
  const double leaf = min(0.06, blade / p.height) * *p.blade_scale;
  const Colour ring("#e9d69a");
  Random structure(p.seed + 741);  // the stems have numbers of their own
  for (int j = 0; j < count; j++) {
    const double a = b.phase + j * golden, q = sqrt(double(j) / count);
    const double h = j ? 0.72 + 0.31 * structure() : 1, r = w * (0.88 + 0.21 * structure());
    const int n = int(min(76.0, max(12.0, rounded(p.height * h / (is_giant ? 0.46 : 0.29)))));
    const V3 foot = polar(a, q * (is_fountain ? 0.11 : 0.094));
    const double arc = (is_fountain ? 0.32 : 0.06) * q * (0.5 + structure());
    const auto path = [&](double t) {
      return foot + upward * (h * t) + polar(a) * (arc * t * t + 0.011 * sin(PI * t)) +
             polar(a + PI / 2) * (0.009 * sin(t * 5));
    };
    const Colour c = b.varied(b.base);
    const auto radius = [&](double t) { return r * (1 - 0.91 * t * t); };
    // The joints of Buddha's belly swell like bottles, widest just above each node.
    const auto swell = [&](double t) {
      return 0.85 + 1.75 * pow(sin(PI * pow(std::fmod(t * n + 1e-6, 1), 0.72)), 1.2) * (1 - 0.8 * t);
    };
    b.sweep(path, [&](double t) { return radius(t) * (is_belly ? swell(t) : 1); }, c,
            {.rows = n * (b.close ? 5 : is_belly ? 4 : 3), .cols = b.close ? 12 : 8,
             .paint = [&](double t, double x, const Colour&, const V3&) {
               return (is_striped && cos(4 * x) > 0.7 ? b.accent : c) * (0.86 + 0.15 * t + 0.09 * cos(3 * x + 2 * t));
             }});
    for (int k = 1; k < n; k++) {
      const double t = double(k) / n;
      b.stem(path(t - 0.035 / n), path(t + 0.029 / n), radius(t) * 1.18, radius(t) * 1.07, c.lerp(ring, 0.43),
             {.cols = b.close ? 12 : 7});
    }
    Random crown(p.seed + 501 + j * 351);
    const double low = is_giant || f == "moso" || is_belly ? 0.44 : 0.27;
    const double start = is_fountain ? 0.16 : low + 0.09 * (2 * crown() - 1);
    for (int k = 0; k < branches; k++) {
      const double t = rounded(n * (start + (0.99 - start) * k / branches)) / n;
      const double dir = a + k * golden + 0.3 * (2 * crown() - 1);
      const double reach = (0.08 + 0.11 * crown()) * (1.26 - 0.95 * t);
      const V3 at = path(t), tip = at + polar(dir, 1, 0.28 + 0.62 * crown()) * reach;
      b.stem(at, tip, radius(t) * 0.27, w * 0.04, c, {.cols = 4});
      for (int i = 0; i <= twigs; i++) {
        const double u = (i + 1.0) / (twigs + 1);
        const double angle = dir + (i % 2 ? -1 : 1) * (1.18 - u + b.random() * 0.28), rise = b.random() * 0.55 + 0.27;
        addSpray(b, at.lerp(tip, u), angle, rise, reach * (0.29 + 0.38 * b.rng()), w, leaf);
      }
    }
    addSpray(b, path(1), a, 1.5, 0.024, w, leaf);
  }
}

// Cordyline. Spiral leaves near the top of a ringed cane.
void redTi(Brush& b) {
  constexpr double height = 0.64;
  b.sweep([](double t) { return V3{0.046 * t * t, height * t, 0}; },
          [](double t) { return 0.021 * (1.28 - 0.49 * t); }, b.base.lerp(Colour("#8a7458"), 0.7),
          {.rows = 32, .tile = 3, .paint = [](double t, double a, const Colour& c, const V3&) {
             return c * (0.93 + 0.12 * sin(73 * t + 3 * a));
           }});
  for (int i = 0; i < b.count; i++) {
    const double t = (i + 0.37) / b.count, l = (0.89 + b.rng() * 0.21) * (1 - 0.3 * pow(t, 5)), length = l * 0.47;
    const Colour tint = b.varied(b.base.lerp(b.accent, 0.6 * b.rng()));
    LeafStyle leaf{.rows = b.close ? 30 : 16, .cols = b.close ? 14 : 8, .arch = length * 0.235, .fold = 0.33,
                   .flare = 0.035, .ripple = 0.074};
    leaf.twist = b.random() * 0.39;
    leaf.curve = b.random() * 0.082;
    b.blade({0.069 * height, height * (0.77 + 0.23 * t), 0}, i * golden + b.phase, length * (1 - 0.64 * t),
            length * (1.52 * t - 0.48), b.width * l, tint, leaf);
  }
}

}  // namespace

Form canopyForm(const Row& nature) {
  if (nature.is("kind", "bamboo")) return bamboo;
  return nature.is("form", "ti") ? redTi : nullptr;
}

}  // namespace treegen
