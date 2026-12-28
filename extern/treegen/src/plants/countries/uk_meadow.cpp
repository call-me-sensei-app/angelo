// Five meadow flowers, from plants/countries/uk-meadow.js.
#include "plants/directions.hpp"
#include "plants/flowers.hpp"
#include "plants/surfaces.hpp"
#include "table.hpp"

namespace treegen {
namespace {

using std::abs, std::cos, std::max, std::sin, std::sqrt;

struct Meadow {
  const Recipe& p;
  const Row& s;
  Random& random;
  Surfaces draw;

  const bool ragged = s.is("form", "ragged");
  const bool silene = ragged || s.is("form", "campion");
  const bool chicory = s.is("form", "chicory");
  const bool foam = s.is("form", "meadowfoam");
  const bool dry = p.variant == "dry";
  const double fade = dry ? 0.93 : p.variant == "faded" ? 0.53 : 0;
  const Colour leaf = Colour(p.leaf).lerp(Colour("#b59455"), fade);
  const Colour tips = Colour(p.tips).lerp(Colour("#e7bc91"), fade);
  const Colour core{s.text("core")};
  const Colour filament = chicory ? Colour("#e1dfff") : core;
  const Colour pollen = foam ? Colour("#cb881a") : core;
  const Colour calyx = silene ? leaf.lerp(Colour("#88394d"), 0.48) : leaf;
  const Colour seed_coat{"#906c41"};
  const Colour bud_colour = calyx.lerp(tips, 0.46);
  const double blade_length = s.number("bladeLength"), blade_width = s.number("bladeWidth");
  const int petals = int(s.number("count"));
  const double size = s.number("size");

  void corolla(const V3& centre, const V3& axis, const Frame& around, double r, double phase);
  void bloom(const V3& base, const V3& dir, bool bud = false);
  void foliage(const V3& node, double angle, double t);
  void grow();
};

void Meadow::corolla(const V3& centre, const V3& axis, const Frame& around, double r, double phase) {
  const Colour colour = tips * (1 + cos(phase) * p.variation * 0.29);
  for (int j = 0; j < petals; j++) {
    const double a = phase + (j + 0.032 * sin(phase + 16 * j)) * 2 * PI / petals;
    const V3 dir = around(a);
    const double length = r * (0.99 + 0.06 * cos(phase + j * turn));
    if (silene) {
      // A short common claw splits into four unequal strips or two rounded lobes.
      const V3 fork = centre + dir * (length * 0.2);
      draw.blade(centre, axis, dir, length * 0.47, r * 0.128, 0, 0, colour,
                 {.panel = 1, .ripple = 0.05, .phase = a});
      const int last = ragged ? 3 : 1;
      for (int lobe = -last; lobe <= last; lobe += 2) {
        const V3 out = around(a + lobe * (ragged ? 0.18 : 0.248));
        draw.blade(fork, axis, out, length * (abs(lobe) == 3 ? 0.49 : 0.81), r * (ragged ? 0.049 : 0.181),
                   r * (0.115 + 0.145 * sin(a + lobe)), r * 0.012, colour,
                   {.panel = 1, .shape = ragged ? 0.63 : 0.44, .flare = 0.57, .ripple = 0.05,
                    .phase = a, .torsion = 0.26 * sin(j + lobe)});
      }
    } else if (chicory) {
      const double rise = r * (0.24 + 0.14 * sin(a * 6));
      const V3 tip = centre + dir * (length * 0.92) + axis * rise;
      draw.blade(centre, axis, dir, length * 0.92, r * 0.116, rise, 0.02 * r, colour,
                 {.panel = 1, .shape = 0, .fold = 0, .flare = 1.02, .cols = 5});
      for (int k = -2; k <= 2; k++)
        draw.blade(tip + around(a + PI / 2) * (k * r * 0.071), axis, dir, r * 0.08, r * 0.019, 0.013 * r, 0,
                   colour, {.panel = 1, .shape = 0, .fold = 0, .flare = -1.92, .rows = 2, .cols = 1});
    } else {
      draw.blade(
          centre, axis, dir, length, r * 0.446, 0.4 * r, -0.092 * r, colour,
          {.panel = 1, .notch = 0.083, .shape = 0.38, .fold = 0.088, .flare = 0.84, .rows = 12, .cols = 8, .phase = a});
      draw.blade(centre, axis, dir, length * 0.53, r * 0.205, r * 0.178, -r * 0.019, core,
                 {.panel = 2, .notch = -0.198, .shape = 0, .fold = 0.131, .flare = 1.97, .cols = 8});
    }
  }
}

void Meadow::bloom(const V3& base, const V3& dir, bool bud) {
  // Keep the same random draws in every stage so stems stay put as buds open.
  const double r = size * (0.88 + 0.22 * random());
  const V3 axis = (up + dir * ((foam ? 0.43 : 0.7) + random())).normalized();
  const double phase = random() * 2 * PI;
  const Frame around(axis);
  const bool closed = !dry && (bud || p.variant == "buds");
  const double neck = silene ? 0.76 : chicory ? 0.52 : 0.25;
  const V3 centre = base + axis * (r * neck);
  draw.bead(base.lerp(centre, 0.5), axis, r * (silene ? 0.24 : 0.2), r * neck * 0.58, calyx, 8, 4, "ribbed");

  // Narrow overlapping bracts enclose chicory heads. The other flowers have five sepals.
  const int sepals = chicory ? 8 : 5;
  const double reach = silene || chicory || closed ? 0.24 : 0.47;
  for (int k = 0; k < sepals; k++) {
    const V3 out = around(phase + (k + 0.5) * 2 * PI / sepals);
    draw.blade(base, axis, out, r * reach, r * (chicory ? 0.09 : 0.135), r * (neck + (closed ? 0.31 : 0.05)),
               -0.065 * r, calyx, {.fold = 0.32, .flare = -0.38, .rows = 5, .cols = 2});
  }
  if (dry && foam) {
    for (int k = 0; k < 5; k++)
      draw.bead(centre + around(k * 2 * PI / 5) * (0.14 * r), axis, 0.092 * r, 0.09 * r,
                seed_coat, 5, 3);
    return;
  }
  if (dry || closed) {
    draw.bead(centre + axis * (r * (dry ? 0.03 : 0.18)), axis, r * (dry ? 0.225 : 0.18),
              r * (dry ? 0.21 : 0.38), dry ? seed_coat : bud_colour, 8, 5, "ribbed");
    return;
  }
  corolla(centre, axis, around, r, phase);
  constexpr double column = 0.1;
  draw.bead(centre + axis * (r * column * 0.5), axis, 0.124 * r, r * column * 0.68, core);
  for (int j = 0; j < (chicory ? petals : 10); j++) {
    const V3 tip = centre + around(j * turn) * (r * (foam ? 0.32 : chicory ? 0.23 : 0.15))
                   + axis * (r * (column + 0.1 + 0.09 * sin(phase + j * turn)));
    draw.tube(centre, tip, 0.019 * r, 0.013 * r, filament, 4);
    draw.bead(tip, axis, 0.033 * r, 0.046 * r, pollen, 4, 3);
  }
}

void Meadow::foliage(const V3& node, double angle, double t) {
  const double scale = 1 - (foam ? 0.32 : 0.65) * t;
  const double length = blade_length * scale * (0.88 + 0.23 * random());
  const double width = blade_width * scale;
  if (foam) {
    const V3 end = beside(node, angle, length * 0.62, length * 0.22);
    draw.tube(node, end, length * 0.025, length * 0.014, leaf, 4);
    for (int k = -3; k <= 3; k++) {
      const V3 start = end.lerp(node, abs(k) * 0.22);
      const double sign = (k > 0) - (k < 0);
      const V3 lobe = ray(angle + sign * 1.11);
      draw.blade(start, up, lobe, length * 0.38, width * 0.78,
                 length * (0.09 + 0.24 * cos(angle + k)), length * 0.075, leaf,
                 {.serration = 0.12, .cols = 2, .torsion = 0.66 * cos(k)});
    }
  } else {
    draw.blade(node, up, ray(angle), length, width, length * (0.12 + t * 0.67), length * 0.23, leaf,
               {.flare = chicory ? -0.57 : 0.36, .ripple = 0.06, .torsion = 0.42 * sin(angle)});
  }
}

void Meadow::grow() {
  const double density = p.density * (p.variant == "sparse" ? 0.5 : p.variant == "peak" ? 1.5 : 1);
  const int count = density ? max(1, int(rounded(s.number("stems") * density))) : 0;
  // Keep stems at least a pixel wide on small projected cards.
  const double minimum = p.isCloseup() ? 0 : 2.45 * s.number("spread") / p.resolution;
  const double girth = foam ? 0.009 : silene ? 0.0037 : 0.0047;
  const double phase = random() * PI * 2;
  for (int i = 0; i < count; i++) {
    const double a = phase + i * turn + 0.26 * random();
    const V3 dir = ray(a);
    const double spread = p.spread * sqrt((i + 0.3) / count);
    const double height = s.number("stature") * (0.81 + 0.19 * random()) - 0.14 * spread;
    const double curve = (random() - 0.5) * p.variation * 0.23;
    const double root = foam ? 0.28 : 0.14;
    V3 previous = dir * (root * spread);
    if (chicory || ragged) {
      for (int j = 0; j < 5; j++) {
        const double angle = a + j * turn;
        if (ragged) {
          foliage(previous, angle, 0);
        } else {
          const double length = blade_length * (0.79 + 0.26 * random());
          const double inclination = 1.35 - 0.4 * random();
          draw.compassLeaf(previous, ray(angle), length, blade_width, inclination, leaf);
        }
      }
    }
    for (int j = 1; j <= 10; j++) {
      const double t = j / 10.0;
      const double extent = foam ? 0.51 * sin(t * PI / 2) : 0.43 * t;
      V3 node = dir * (spread * (root + extent)) + ray(a + PI / 2, curve * sin(t * PI));
      node.y = height * t * (1 + 0.31 * curve * sin(j));
      node.x += p.lean * node.y + (p.variant == "windswept" ? 0.095 * p.spread * t * t : 0);
      draw.tube(previous, node, max(minimum, girth * (1.06 - 0.6 * t)), max(minimum, girth * (1 - 0.6 * t)), leaf);
      previous = node;
      const double angle = a + j * (silene ? PI / 2 : turn);
      if (j <= (foam || silene ? 6 : 9)) {
        foliage(node, angle, t);
        if (silene) foliage(node, angle + PI, t);
      }
      if (!foam && j >= (chicory ? 4 : 7) && j <= 9) {
        const V3 side = ray(angle);
        const double reach = chicory ? 0.116 : 0.087;
        const V3 end = node + side * (reach * (0.63 + 0.37 * random())) + up * (height * (1 - t) * 0.66);
        draw.tube(node, end, max(minimum, girth * 0.68), max(minimum, girth * 0.39), leaf, 5);
        if (chicory) bloom(node, side, j % 2 == 0);
        const bool bud = random() < 0.26;
        bloom(end, side, bud);
      }
    }
    bloom(previous, dir);
  }
}

}  // namespace

void drawUkMeadow(const Recipe& p, const Row& s, Sink& sink, Random& random, bool) {
  Meadow{p, s, random, Surfaces(sink, p)}.grow();
}

}  // namespace treegen
