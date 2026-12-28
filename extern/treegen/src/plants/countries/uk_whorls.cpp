// Bedstraws, woodruff, crosswort and valerians. Ported from plants/countries/uk-whorls.js.
#include "plants/directions.hpp"
#include "plants/flowers.hpp"
#include "plants/surfaces.hpp"
#include "table.hpp"

namespace treegen {
namespace {

using std::max, std::sin, std::sqrt;

// These stems measure angles in the frame of an upright flower, starting along -Z.
const Frame radial(up);

V3 at(const V3& base, double angle, double reach, double rise) {
  return base + radial(angle) * reach + up * rise;
}

struct Whorls {
  const Recipe& p;
  const Row& s;
  Random& random;
  Surfaces draw;
  bool card;

  const bool lady = p.species == "Lady's Bedstraw";
  const bool woodruff = p.species == "Sweet Woodruff";
  const bool cross = s.is("form", "axillary");
  const bool valerian = s.is("form", "corymb");
  const bool dwarf = p.species == "Marsh Valerian";
  const bool buds = p.variant == "buds" || p.variant == "young";
  const bool dry = p.variant == "dry" || p.variant == "ripe";
  const double fade = dry ? 0.91 : p.variant == "faded" ? 0.52 : 0;
  const Colour leaf = Colour(p.leaf).lerp(Colour("#b58a4b"), fade);
  const Colour tips = Colour(p.tips).lerp(Colour("#e2bd94"), fade);
  const Colour core = Colour(s.text("core")).lerp(Colour("#855634"), fade);
  const Colour stem = leaf.lerp(Colour(dwarf ? "#ac4544" : "#c3ce70"), 0.37);
  const Colour bud = tips.lerp(valerian ? core : stem, 0.56);

  const double line = card ? 2.55 * s.number("spread") / p.resolution : 0;
  const double girth = valerian || woodruff ? 0.0039 : 0.0026;
  const double blade_length = s.number("bladeLength");
  const double blade_width = s.number("bladeWidth");
  const double flower_size = s.number("size");
  const int petals = int(s.number("count"));

  double vary(double range = 0.55) { return 1 + (random() - 0.5) * range * p.variation; }

  void stalk(const V3& from, const V3& to, double start, double end) {
    draw.tube(from, to, max(start, line), max(end, line), stem, valerian ? 6 : 4);
  }

  void leaflet(const V3& base, double angle, double length, double width, double rise, double shape, double flare,
               double serration = 0) {
    const Colour colour = leaf * vary(0.84);
    const double torsion = (random() - 0.5) * 1.57;
    draw.blade(base, up, radial(angle), length, max(line, width), rise, length * 0.14, colour,
               {.serration = serration, .shape = shape, .fold = lady ? -0.55 : 0.24, .flare = flare,
                .ripple = 0.09, .rows = serration ? 12 : lady ? 5 : 8, .cols = width > 0.008 ? 4 : 2,
                .phase = angle, .torsion = torsion});
  }

  void whorl(const V3& base, double a, double scale, double lift) {
    const int leaves = lady ? 10 : woodruff ? (scale < 0.94 ? 6 : 8) : 4;
    for (int j = 0; j < leaves; j++) {
      const double length = blade_length * scale * vary();
      const double angle = a + (2 * PI * j + 0.28 * random()) / leaves;
      const double rise = length * (lift + 0.5 * random() - 0.3);
      leaflet(base, angle, length, blade_width * scale, rise, lady ? 0.3 : cross ? 0.56 : 0.81,
              cross ? -0.63 : 0.46);
    }
  }

  // Valerian has opposite pinnate leaves that end in a single leaflet.
  void pinnate(const V3& base, double a, double scale, double lift) {
    const double length = blade_length * scale * vary();
    const V3 tip = at(base, a, length * 0.68, length * lift);
    draw.tube(base, tip, max(0.0019, line * 0.66), max(0.0007, line * 0.43), stem, 4);
    const int pairs = dwarf ? 2 : 6;
    const double width = blade_width * scale;
    for (int j = 0; j < pairs; j++) {
      const double t = 0.24 + 0.66 * j / pairs;
      const double size = 0.7 + 0.45 * t;
      const V3 joint = base.lerp(tip, t);
      for (int sign : {-1, 1}) {
        const double angle = a + sign * (1.42 - 0.54 * t) * vary();
        const double rise = length * size * (0.31 * random() - 0.21);
        leaflet(joint, angle, length * size * 0.31, width * size * (dwarf ? 0.4 : 1), rise, 0.68,
                -0.18, dwarf ? 0 : 0.16);
      }
    }
    const double rise = length * (0.31 * random() - 0.23);
    leaflet(tip, a, length * 0.35, width, rise, 0.64, -0.44, dwarf ? 0 : 0.17);
  }

  void fruit(const V3& base, const V3& axis, const Frame& around, double r) {
    if (valerian) {
      draw.bead(base, axis, 0.29 * r, 0.77 * r, core, 5, 3);
      const V3 start = base + axis * (0.63 * r);
      for (int j = 0; j < 5; j++)
        draw.blade(start, axis, around(j * turn), 0.8 * r, 0.09 * r, r, -0.21 * r, tips, {.rows = 3, .cols = 1});
      return;
    }
    // Paired rounded fruits in bedstraws.
    for (int j = 0; j < 2; j++) {
      const V3 side = around(PI * j);
      const V3 point = base + side * (0.28 * r);
      draw.bead(point, axis, 0.32 * r, 0.35 * r, core, 5, 3);
    }
  }

  void floret(const V3& base, double a, double tilt, double r) {
    const V3 axis = (radial(a) * tilt + up).normalized();
    const Frame around(axis);
    const bool closed = random() < 0.18;
    if (dry || (p.variant == "faded" && closed)) return fruit(base, axis, around, r);
    if (buds || closed) return draw.bead(base, axis, 0.47 * r, 0.66 * r, bud, 6, 3);

    const V3 face = base + axis * (r * (valerian ? 1.23 : woodruff ? 0.65 : 0.09));
    if (valerian || woodruff) draw.tube(base, face, 0.17 * r, 0.32 * r, valerian ? bud : tips, 5);
    draw.bead(face, axis, r * 0.26, r * 0.24, core, 5, 2);
    for (int j = 0; j < petals; j++) {
      const V3 petal = around(a + 2 * PI * j / petals);
      draw.blade(face, axis, petal, r, r * (valerian ? 0.43 : 0.38), r * 0.22, -0.09 * r, tips,
                 {.panel = 1, .shape = valerian ? 0.44 : 0.76, .flare = 0.48,
                  .rows = card ? 2 : cross || woodruff ? 7 : lady ? 3 : 4, .cols = 2});
    }
    if (card || !(valerian || woodruff || cross)) return;
    const int stamens = valerian ? 3 : 4;
    for (int j = 0; j < stamens; j++) {
      const V3 side = around(a + (j + 0.5) * 2 * PI / stamens);
      const double rise = r * (valerian ? 0.94 + 0.36 * sin(a + j * turn) : 0.35);
      const V3 end = face + side * (r * 0.44) + axis * rise;
      draw.tube(face, end, 0.045 * r, 0.031 * r, tips, 3);
      draw.bead(end, axis, 0.095 * r, 0.086 * r, valerian ? tips : core, 3, 2);
    }
  }

  void cluster(const V3& base, double a, double radius, int forks, int flowers) {
    const double spread = radius * (buds ? 0.66 : 1);
    const double reach = spread / sqrt(forks);
    for (int j = 0; j < forks; j++) {
      const double angle = a + turn * j;
      const double t = sqrt(double(j) / forks);
      const double lift = 0.84 - 0.44 * t * t;
      const V3 fork = at(base, angle, spread * t, spread * lift * vary(0.68));
      draw.tube(base, fork, max(0.0012, line * 0.54), max(0.00062, line * 0.38), stem, 4);
      for (int k = 0; k < flowers; k++) {
        const double b = angle + turn * k;
        const double d = sqrt(double(k) / flowers);
        const V3 point = at(fork, b, reach * d, reach * (1.1 - 0.39 * d * d) * vary());
        draw.tube(fork, point, 0.00071, 0.0004, stem, 3);
        const double size = flower_size * vary();
        floret(point, b, 0.13 + 0.95 * d, max(line * 1.54, size));
      }
    }
  }

  void branch(const V3& node, double angle, double t, double height) {
    const double a = angle + 0.56 * (random() - 0.5);
    const double reach = (1 - t) * (lady ? 0.15 : 0.29) * vary(1.12);
    const double rise = (height - node.y) * (valerian ? 0.88 : 0.62) * vary(0.74);
    const V3 elbow = at(node, a, reach * 0.65, rise * 0.42);
    const V3 tip = at(node, a + 0.35 * (random() - 0.5), reach, rise);
    stalk(node, elbow, girth * 0.69, girth * 0.54);
    stalk(elbow, tip, girth * 0.54, 0.0011);
    if (lady) {
      whorl(elbow, a, 0.63, 0.48);
      if (reach > 0.061) {
        const V3 fork = at(elbow, a + 1.2, 0.041, rise * 0.32);
        stalk(elbow, fork, 0.0013, 0.0008);
        cluster(fork, a, 0.014, 2, 3);
      }
    }
    cluster(tip, a, valerian ? 0.022 : lady ? 0.021 : 0.026,
            valerian ? 5 : 3, lady ? 8 : 6);
  }

  void floweringStem(double a, double height, double radius) {
    const double bend = (random() - 0.5) * 0.21;
    const double sweep = (random() - 0.5) * 0.066;
    const double drift = p.variant == "windswept" ? 0.2 * p.spread : 0;
    const auto stemPoint = [&](double t) {
      const double reach = woodruff ? 0.56 + 0.08 * t : dwarf ? 0.39 + 0.19 * t : 0.15 + 0.39 * t;
      const V3 start = radial(a) * (radius * reach + sweep * sin(2 * PI * t));
      V3 point = at(start, a + PI / 2, bend * sin(PI * t), height * t);
      point.x += height * t * p.lean + drift * t * t;
      return point;
    };
    V3 base = stemPoint(0);
    if (dwarf) {
      for (int j = 0; j < 5; j++) {
        const double length = 0.163 * vary();
        const double rise = 0.017 + 0.076 * random();
        leaflet(base, a + j * turn, length, 0.043, rise, 0.52, 1.35);
      }
    }
    const int nodes = dwarf ? 5 : woodruff ? 6 : cross ? 11 : valerian ? 9 : 14;
    for (int j = 1; j <= nodes; j++) {
      // Short internodes at the foot of the stem, then again below the flowers.
      const double u = j == nodes ? 1 : (j + 0.45 * (random() - 0.5)) / nodes;
      const double t = u - (lady ? 0.026 : 0.065) * sin(2 * PI * u);
      const V3 node = stemPoint(t);
      const double angle = a + j * (PI / 2) + 0.35 * random();
      stalk(base, node, girth * (1.04 - 0.38 * t), girth * (1 - 0.38 * t));
      base = node;
      if (valerian) {
        if (t < 0.85) {
          const double lift = 0.36 * t + 0.29 * random();
          const double scale = 1.11 - 0.95 * t * t;
          pinnate(node, angle, scale, lift);
          pinnate(node, angle + PI, scale, lift);
        }
      } else if (cross || j < nodes) {
        whorl(node, angle, 1.14 - (woodruff ? 0.34 : 0.65) * std::pow(t, 3), t * 0.43);
      }
      if (j == nodes || woodruff) continue;
      if (cross) {
        if (t <= 0.42) continue;
        for (double side : {0.0, PI}) {
          const V3 axil = at(node, angle + side, 0.023, dry ? -0.015 : 0.015);
          draw.tube(node, axil, 0.0013, 0.001, stem, 4);
          cluster(axil, angle + side, 0.013, 2, 4);
        }
      } else if (t >= (lady ? 0.63 : 0.73)) {
        branch(node, angle, t, height);
        branch(node, angle + PI, t, height);
      }
    }
    if (woodruff) cluster(base, a, 0.056, 5, 3);
    else if (valerian) cluster(base, a, dwarf ? 0.046 : 0.032, 10, 10);
    else if (!cross) cluster(base, a, 0.025, 5, 7);
  }
};

}  // namespace

void drawUkWhorls(const Recipe& p, const Row& s, Sink& sink, Random& random, bool is_picture) {
  // Both balanced cards and the reduced closeup mesh use projected cutouts.
  Whorls plant{p, s, random, Surfaces(sink, p), is_picture && p.resolution <= 512};
  const double density = p.density * (p.variant == "sparse" ? 0.5 : p.variant == "peak" ? 1.4 : 1);
  const int count = density ? max(1, int(rounded(s.number("stems") * density))) : 0;
  const double phase = random() * 2 * PI;
  for (int i = 0; i < count; i++) {
    const double angle = phase + turn * i + 0.36 * random();
    const double height = s.number("stature") * (i ? 0.61 + 0.36 * random() : 1);
    const double radius = p.spread * sqrt((i + 0.22) / count) * plant.vary(0.32);
    plant.floweringStem(angle, height, radius);
  }
}

}  // namespace treegen
