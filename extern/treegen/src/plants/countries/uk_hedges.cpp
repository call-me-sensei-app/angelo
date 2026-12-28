// Agrimony along British hedges. Ported from plants/countries/uk-hedges.js.
#include "plants/flowers.hpp"
#include "plants/surfaces.hpp"
#include "table.hpp"

namespace treegen {

using std::max, std::min;

void drawUkHedges(const Recipe& p, const Row& s, Sink& sink, Random& random, bool is_picture) {
  Surfaces draw(sink, p);
  const Frame ray(up);
  const bool dry = p.variant == "dry", buds = p.variant == "buds";
  const double fade = dry ? 1 : p.variant == "faded" ? 0.53 : 0;
  const Colour leaf = Colour(p.leaf).lerp(Colour("#a98a50"), fade);
  const Colour yellow = Colour(p.tips).lerp(Colour("#e3bc75"), fade);
  const Colour pollen(s.text("core")), burr(dry ? "#946633" : "#8d8543");
  const double density = p.density * (p.variant == "sparse" ? 0.5 : 1);
  const int count = density ? max(1, int(rounded(s.number("stems") * density))) : 0;
  const double blade_length = s.number("bladeLength"), blade_width = s.number("bladeWidth");
  const double flower_size = s.number("size");
  const int petals = int(s.number("count"));

  // Closeups also project cards for reduced meshes. Thicken the stalks only for the picture.
  const double texel = is_picture ? 1 / p.resolution : 0;
  const double stalk_radius = max(0.0016, 1.5 * texel), tip_radius = max(0.001, 1.25 * texel);
  const double min_radius = 2.7 * s.number("spread") * texel;
  auto radius = [=](int j) { return max(min_radius, 0.004 - j * 0.0002); };
  const double phase = random() * PI * 2;
  for (int i = 0; i < count; i++) {
    const double angle = phase + i * 2.4 + 0.3 * random();
    const double spread = p.spread * std::sqrt((i + 0.3) / count);
    const double height = s.number("stature") - 0.21 * random();
    const double bend = (random() - 0.5) * 0.23 * p.variation;
    auto stem = [&](double t) {
      V3 point = ray(angle) * (spread * (0.15 + 0.54 * t));
      point += ray(angle + PI / 2) * (bend * std::sin(PI * t));
      point.y = height * t;
      point.x += p.lean * point.y + (p.variant == "windswept" ? 0.095 * t * t : 0);
      return point;
    };
    for (int j = 0; j < 12; j++)
      draw.tube(stem(j / 12.0), stem((j + 1) / 12.0), radius(j), radius(j + 1), leaf, 5);

    // Interrupted pinnate leaves taper up the stem, each ending in a larger leaflet.
    for (int j = 0; j < 8; j++) {
      const V3 base = stem(0.05 + j * j * 0.011 + 0.016 * random());
      const double bearing = angle + j * 2.4;
      const double length = blade_length * (1 - 0.059 * j) * (0.89 + 0.19 * random());
      V3 tip = base + ray(bearing) * length;
      tip.y += length * (0.2 + 0.51 * random());
      draw.tube(base, tip, stalk_radius, tip_radius, leaf, 4);
      for (int k = -5; k <= 5; k++) {
        const V3 joint = base.lerp(tip, 1 - 0.15 * std::abs(k));
        const int sign = (k > 0) - (k < 0);
        const V3 dir = ray(bearing + sign * (1.1 + 0.04 * std::abs(k)));
        const double scale = !k ? 1 : k % 2 ? 0.83 : 0.34;
        const double size = length * 0.5 * scale;
        const double width = blade_width * scale * length / blade_length;
        const double torsion = 1.2 * (random() - 0.5);
        draw.blade(joint, up, dir, size, width, size * 0.27, size * 0.15, leaf,
                   {.serration = 0.24, .ripple = 0.14, .rows = 12, .cols = 2, .torsion = torsion});
      }
    }

    // Flowers open from the bottom upwards, leaving ribbed burrs below a cap of buds.
    const double first = (p.variant == "peak" ? 0.02 : 0.22) + 0.2 * random();
    for (int j = 0; j < 29; j++) {
      const double t = j / 28.0;
      const V3 base = stem(0.65 + 0.35 * t * (1.7 - 0.7 * t));
      const bool spent = dry || (!buds && t < first);
      const bool bud = buds || t > 0.74;
      const V3 axis = (ray(angle + j * 2.4) + up * (spent ? -0.54 : bud ? 1.4 : 0.46)).normalized();
      const double size = flower_size * (1 - 0.39 * t * t);
      const V3 head = base + axis * size;
      // Limit the projected stalk so it cannot hide the small yellow flowers.
      draw.tube(base, head, min(stalk_radius, 0.6 * flower_size), min(tip_radius, 0.5 * flower_size), leaf, 4);
      const Frame radial(axis);
      if (spent) {
        draw.bead(head, axis, size * 0.42, size * 0.62, burr, 16, 3, "ribbed");
        for (int k = 0; k < 8; k++)
          draw.blade(head, axis, radial(k * PI / 4), 0.56 * size, 0.057 * size, 0.73 * size, 0, burr,
                     {.rows = 2, .cols = 2});
        continue;
      }
      if (bud) {
        draw.bead(head, axis, size * 0.42, size * 0.62, leaf, 8, 3);
        continue;
      }
      for (int k = 0; k < petals; k++) {
        const V3 out = radial(k * 2 * PI / petals);
        draw.blade(head, axis, out, size, 0.45 * size, 0.27 * size, -0.09 * size, yellow,
                   {.panel = 1, .shape = 0.54, .flare = 0.63, .rows = 5, .cols = 2});
        draw.blade(head, axis, out, 0.27 * size, 0.05 * size, 0.38 * size, 0, pollen,
                   {.panel = 1, .flare = 1, .rows = 2, .cols = 2});
      }
      draw.bead(head, axis, size * 0.28, size * 0.21, pollen, 7, 3);
    }
  }
}

}  // namespace treegen
