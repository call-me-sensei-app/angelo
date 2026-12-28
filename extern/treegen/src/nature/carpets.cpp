// Fern moss. Ported from nature/carpets.js.
#include "nature/forms.hpp"

namespace treegen {

using std::sin, std::sqrt;

namespace {

// Creeping stems with side shoots like feathers.
void fernMoss(Brush& b) {
  for (int i = 0; i < b.count; i++) {
    const double a = i * golden + b.phase, q = sqrt(double(i) / b.count);
    b.rng();  // keeps the order of the numbers from an older version
    const V3 foot = polar(a, q * 0.579);
    const double h = (1 - 0.25 * q) * (0.68 + 0.32 * b.rng());
    const Colour tint = b.varied(b.base, 0.59);
    for (int j = 0; j < 9; j++)
      b.blade(foot, a + j * golden, 0.55, 0.267, 0.118, tint,
              {.rows = 5, .cols = 2, .edge = [](double t, double) { return 0.74 + 0.26 * sin(t * 7 * PI); }});
    const auto path = [&](double t) {
      return foot + polar(a + 0.33 * sin(3 * t + i)) * (1.65 * t) + upward * (h * (t + 0.25 * sin(t * PI)));
    };
    b.sweep(path, [](double t) { return 0.024 * (1 - 0.9 * t); }, tint, {.rows = 11, .cols = 5});
    for (int j = 0; j < 29; j++) {
      const double t = (j + 0.8) / 30, size = 0.36 * (1 - t * t);
      b.blade(path(t), a + (j % 2 ? 1 : -1) * 1.06, size, 0.071, 0.064 * (1 - 0.62 * t),
              tint.lerp(b.accent, 0.23 + 0.59 * t),
              {.rows = b.close ? 15 : 9, .cols = 2, .arch = size * 0.29, .fold = 0.51, .edge = [](double v, double) {
                 return 0.64 + 0.37 * sin(9 * PI * v);
               }});
    }
  }
}

}  // namespace

Form carpetForm(const Row& nature) { return nature.is("form", "feather") ? fernMoss : nullptr; }

}  // namespace treegen
