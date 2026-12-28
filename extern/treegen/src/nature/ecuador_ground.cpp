// A carpet weed of the Galapagos. Ported from nature/ecuador-ground.js.
#include "nature/forms.hpp"

namespace treegen {

using std::sin;

namespace {

// Fleshy leaves in pairs, red on two of three shoots.
void carpetWeed(Brush& b) {
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + golden * i, l = 0.29 + 0.711 * b.rng();
    const Colour tint = b.base.lerp(b.accent, i % 3 ? 0.116 : 0.845);
    V3 at;
    for (int j = 0; j < 9; j++) {
      const V3 tip = polar(a + 0.109 * sin(j), l * (j + 1) / 9, 0.021 + 0.037 * b.rng());
      b.stem(at, tip, 0.015, 0.012, tint);
      for (const int sign : {-1, 1}) {
        const V3 axis = polar(a + sign * 1.12, 1, 0.74 + 0.72 * b.rng()).normalized();
        b.bead(tip + axis * 0.057, b.width, 0.078, tint, {.axis = axis, .rows = 4, .cols = 5});
      }
      at = tip;
    }
    if (i % 7 == 0) b.bloom(at + upward * 0.058, 0.057, Colour("#fffde9"), 5, 1, 0.35, {.is_small = true});
  }
}

}  // namespace

Form ecuadorGroundForm(const Row& nature) { return nature.is("form", "edmonstonei") ? carpetWeed : nullptr; }

}  // namespace treegen
