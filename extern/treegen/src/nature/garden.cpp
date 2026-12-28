// African marigolds and the crops of warm countries. Ported from nature/garden.js.
#include "nature/forms.hpp"
#include "nature/parts.hpp"

namespace treegen {

using std::cos, std::max, std::pow, std::sin, std::sqrt;

namespace {

// Round double heads as whorls of ruffled petals.
const std::vector<Whorl> pompom = {
    {12, 1.7, 2.15, 1, 0.23},    {12, 1.35, 1.75, 1, 0.22}, {12, 1.02, 1.35, 0.98, 0.21},
    {10, 0.7, 1.05, 0.9, 0.2},   {8, 0.4, 0.75, 0.82, 0.2}, {6, 0.12, 0.5, 0.72, 0.2},
};

void marigold(Brush& b) {
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + golden * i, h = 0.58 + 0.42 * b.rng(), r = sqrt(double(i) / b.count);
    const auto path = [&](double t) {
      return polar(a + 0.15 * sin(6 * t + i), r * (0.23 + 0.25 * t), h * t + 0.037 * sin(t * PI * 2));
    };
    b.sweep(path, [](double t) { return 0.007 * (1.07 - 0.58 * t); }, b.base, {.rows = 8, .cols = 5});
    for (int k = 0; k < 9; k++) {
      const double t = (k + 0.5) / 9, size = 0.078 * (0.8 + 0.35 * b.rng()) * (1.1 - 0.4 * t);
      const Colour tint = b.varied(b.base);
      addCompound(b, path(0.13 + 0.852 * t), k * golden + a, size, 3, tint,
                  {.rise = 0.45 + 0.3 * b.random(), .wide = 0.19, .droop = 0.4, .tip = 1, .tooth = 0, .rows = 3,
                   .cols = 2});
    }
    addFlower(b, path(1), 0.078 * max(0.8, h), b.varied(b.accent), pompom,
              {.axis = polar(a, 0.3, 0.95).normalized(), .tip = 0.3, .cup = 0.2, .sepals = 5, .stalk = 0.2,
               .turn = i, .petal = [&](SheetStyle& petal) {
                 petal.wave = 0.3;
                 petal.waves = 1.5;
                 petal.rows = b.close ? 9 : 5;
                 petal.cols = 2;
                 petal.light = {0.62, 1.08};
               }});
  }
}

// --- Crops ------------------------------------------------------------------

void tobacco(Brush& b) {
  b.stem({}, upward, 0.022, 0.005, b.base, {.cols = 12});
  for (int i = 0; i < b.count; i++) {
    const double a = i * golden + b.phase, t = (i + 0.5) / b.count;
    b.blade(upward * (0.07 + 0.78 * t), a, 0.38 - 0.19 * t, 0.19 * t - 0.079, b.width * (1 - 0.51 * t), b.base,
            {.arch = 0.15, .twist = 0.31 * b.random(), .ripple = 0.16});
    if (i >= 9) continue;
    const V3 at = polar(a, 0.058, 1 + 0.085 * b.rng());
    b.stem(upward, at, 0.004, 0.009, b.base);
    b.bloom(at, 0.036, b.accent, 5, 1, 0.57, {.is_small = true});
  }
}

void addCocoaPod(Brush& b, int i, double a, const Colour& bark) {
  const V3 pod = polar(a, 0.074, 0.23 + i * 0.056);
  b.stem(upward * (pod.y + 0.043), pod, 0.006, 0.005, bark);
  b.bead(pod, 0.037, 0.082, b.varied(b.accent),
         {.axis = polar(a, 0.34, -0.94).normalized(), .rows = 11, .cols = 24,
          .shape = [](double z, double x) { return (1 + 0.119 * cos(10 * x)) * (1 + 0.19 * z); }});
}

// Tea, coffee and cocoa: a trunk with side branches full of leaves.
void plantations(Brush& b) {
  const bool is_tea = b.form == "tea", is_coffee = b.form == "coffee", is_cocoa = b.form == "cocoa";
  const Colour bark("#705342");
  const double w = b.width;
  b.stem({}, upward, is_cocoa ? 0.043 : 0.022, 0.005, bark, {.cols = 12});
  for (int i = 0; i < b.count; i++) {
    const double a = i * golden + b.phase, t = (i + 0.5) / b.count;
    const V3 start = upward * (is_tea ? 0.031 : (is_cocoa ? 0.38 : 0.126) + t * (is_cocoa ? 0.54 : 0.722));
    const V3 end = polar(a, (is_tea ? 0.57 : 0.486) * (1 - 0.58 * t * t * t),
                         is_tea ? 0.54 + 0.29 * t + 0.18 * b.rng() : start.y + 0.106 + 0.131 * b.rng());
    const double sway = b.random() * 0.069;
    const auto path = [&](double u) {
      return start.lerp(end, u) + polar(a + PI / 2) * (sway * sin(PI * u)) +
             upward * ((is_tea ? -0.07 : 0.048) * sin(PI * u));
    };
    b.sweep(path, [=](double u) { return 0.003 + (is_tea ? 0.013 : 0.009) * (1 - u); }, bark, {.rows = 9, .cols = 7});
    const int nodes = is_tea ? 16 : 9;
    for (int j = 1; j <= nodes; j++) {
      const double u = double(j) / nodes;
      const V3 at = path(is_tea ? 0.19 + 0.81 * u : u);
      // Coffee has its leaves in pairs, the others on alternating sides.
      for (int k = 0; k < (is_coffee ? 2 : 1); k++) {
        const int sign = is_coffee ? 1 - 2 * k : j % 2 ? 1 : -1;
        const double dir = a + sign * (1.43 - 0.66 * u) + b.random() * (is_tea ? 0.89 : 0.36);
        const double size = (0.84 + b.rng() * 0.32) * (1 - 0.23 * pow(u, 4));
        const double rise = (is_tea ? 0.062 : is_cocoa ? -0.089 : -0.034) + 0.069 * b.random();
        LeafStyle leaf{.rows = b.close ? 20 : 11, .cols = b.close ? 10 : 6};
        leaf.arch = (0.021 + 0.029 * b.rng()) * size;
        leaf.twist = b.random() * 0.49;
        leaf.curve = b.random() * w * 0.43;
        leaf.ripple = is_coffee ? 0.139 : 0.073;
        leaf.power = is_tea ? 0.64 : 0.78;
        b.blade(at, dir, size * w * (is_cocoa ? 4.2 : is_tea ? 4.08 : 3.35), rise,
                w * size * (is_coffee ? 0.74 : is_tea ? 1.14 : 1),
                is_tea ? b.base.lerp(b.accent, pow(u, 4) * 0.64) : b.base * (0.71 + 0.43 * u), leaf);
        for (int n = 0; is_coffee && j < 8 && n < 3; n++) {
          const V3 berry = at + polar(dir + n) * 0.021 + upward * (0.011 * b.random());
          b.bead(berry, 0.014, 0.016, b.rng() < 0.74 ? b.accent : b.base, {.rows = 6, .cols = 9});
        }
      }
    }
    if (is_cocoa) addCocoaPod(b, i, a, bark);
  }
}

}  // namespace

Form gardenForm(const Row& nature) {
  if (nature.is("form", "marigold")) return marigold;
  if (nature.is("form", "tobacco")) return tobacco;
  return isOneOf(nature.text("form"), {"tea", "coffee", "cocoa"}) ? plantations : nullptr;
}

}  // namespace treegen
