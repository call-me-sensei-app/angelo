// Three heads of flowers that are built in their own way. Ported from plants/inflorescences.js.
#include "plants/flower_parts.hpp"

namespace treegen {

using std::cos, std::pow, std::sin;

namespace {

// Bells that hang from one side of a bent stem. They stay hollow, and their six tips curl away from the mouth.
void drawBluebells(Flower& f, const V3& base, const V3& out, double r, const Colour& colour) {
  Random& random = f.random;
  const V3 side = out.cross(up);
  V3 last = base;
  for (int i = 0; i < f.s.count; i++) {
    const double t = double(i + 1) / f.s.count;
    const V3 point = base + out * (0.226 * t * t) + up * (0.61 * t - 0.4 * t * t);
    f.draw.tube(last, point, 0.0038, 0.0031, f.leaf, 5);
    last = point;
    const V3 axis = (out * (0.24 + 0.12 * random()) + side * (i % 2 ? 0.63 : -0.63) - up).normalized();
    const V3 neck = point + axis * 0.04;
    f.draw.tube(point, neck, 0.0024, 0.0015, f.leaf, 4);
    const double length = r * (1.28 - 0.37 * t);
    const V3 rim = neck + axis * length;
    const Frame around(axis);
    const Colour shade = colour * (0.85 + 0.31 * random());
    f.draw.tube(neck, rim, 0.14 * length, 0.28 * length, shade, 10);
    for (int j = 0; j < 6; j++) {
      const V3 direction = around(j * PI / 3);
      f.draw.blade(rim + direction * (length * 0.265), axis, direction, length * 0.22, length * 0.155, -length * 0.04,
                   length * 0.19, shade, {.panel = 1, .rows = 5, .cols = 2});
      f.draw.bead(rim + direction * (length * 0.118), axis, length * 0.027, length * 0.079, f.core, 4, 2);
    }
  }
}

// Buds stand upright at the tip, and the older open tubes hang below them.
void drawPoker(Flower& f, const V3& base, const V3& out, double r, const Colour& colour) {
  Random& random = f.random;
  constexpr double height = 0.274;
  f.draw.tube(base, base + up * height, 0.011, 0.005, f.leaf);
  for (int i = 0; i < f.s.count; i++) {
    const double t = i / (f.s.count - 1.0);
    const V3 axis = (out.turned(up, i * turn) + up * (-1.48 + 2.52 * t * t)).normalized();
    const V3 root = base + up * (t * height);
    const double length = r * (1.13 + 0.18 * random() - 0.42 * pow(t, 5));
    const V3 end = root + axis * length;
    const Colour shade = f.core.lerp(colour, clamp(2.25 * t - 0.38)) * (0.85 + random() * 0.33);
    const double width = r * (0.143 + 0.061 * (1 - t));
    f.draw.tube(root, end, width * 0.68, width, shade, 7);
    if (t > 0.68) f.draw.bead(end, axis, width, width * 1.47, shade, 6, 3);
    else f.draw.tube(end, end + axis * (length * 0.22), 0.0013, 0.0006, f.core, 4);
  }
}

// A single flower that nods. Its six blades turn back above the anthers.
void drawTroutLily(Flower& f, const V3& base, const V3& out, double r, const Colour& colour) {
  V3 last = base;
  for (int i = 1; i <= 9; i++) {
    const double a = i * PI / 9;
    const V3 next = base + out * (0.071 * (1 - cos(a))) + up * (0.095 * sin(a));
    f.draw.tube(last, next, 0.006, 0.005, f.leaf);
    last = next;
  }
  const V3 axis = (out * 0.31 - up).normalized();
  const Frame around(axis);
  for (int i = 0; i < 6; i++) {
    const V3 direction = around(i * PI / 3);
    f.draw.blade(last, axis, direction, 0.87 * r, 0.219 * r, -0.59 * r, 0.51 * r, colour,
                 {.panel = 2, .fold = 0.26, .flare = -0.46, .rows = 16, .cols = 6});
    const V3 end = last + axis * (r * 0.61) + direction * (0.14 * r);
    f.draw.tube(last, end, r * 0.022, r * 0.013, colour, 5);
    f.draw.bead(end, axis, r * 0.039, r * 0.143, f.core, 6, 3);
  }
}

}  // namespace

HeadDrawer spireHead(std::string_view form) {
  if (form == "bells") return drawBluebells;
  if (form == "torch") return drawPoker;
  return form == "trout" ? drawTroutLily : nullptr;
}

}  // namespace treegen
