// Goeppertia veitchiana, a patterned leaf of the rain forest. Ported from nature/understory.js, whose other forms are
// in jungle.cpp.
#include "nature/forms.hpp"

namespace treegen {

using std::abs, std::cos, std::sin, std::sqrt;

namespace {

// The veins are placed in leaf coordinates, so that they follow the folds even on a drooping blade.
void patternedLeaves(Brush& b) {
  for (int i = 0; i < b.count; i++) {
    const double a = i * golden + b.phase + b.random() * 0.16, t = (i + b.rng()) / b.count;
    const V3 at = polar(a, 0.094 * sqrt(1 - t));
    const V3 root = at + polar(a, 0.55 * (1 - 0.71 * t), 0.31 + t * 0.47 + b.random() * 0.083);
    b.stem(at, root, 0.011, 0.006, b.base);
    const double scale = 0.88 + b.rng() * 0.22, length = 0.501 * scale * (1 - 0.39 * t), down = -0.103 + 0.432 * t;
    b.blade(root, a, length, down, b.width * scale, b.base,
            {.rows = b.close ? 40 : 24, .cols = b.close ? 20 : 12, .arch = 0.087, .fold = 0.236,
             .twist = b.random() * 0.21, .power = 0.719, .flare = -0.18, .ripple = 0.04,
             .paint = [&](double s, double x, const Colour& c) {
               const double u = abs(x), rib = cos((s - 0.15 * u) * 16 * PI);
               return c.lerp(b.accent, u < 0.04                 ? 0.91
                                       : u > 0.83 && u < 0.99   ? 0.84
                                       : u < 0.41 + 0.227 * rib ? 0.654
                                                                : 0.019);
             },
             .mid = [&](double s) { return root + polar(a, length * s, down * s + 0.083 * sin(PI * s)); }});
  }
}

}  // namespace

Form understoryForm(const Row& nature) { return nature.is("form", "veitchiana") ? patternedLeaves : nullptr; }

}  // namespace treegen
