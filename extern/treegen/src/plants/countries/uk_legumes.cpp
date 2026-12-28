// Pea flowers, yellow rattle, snapdragon and toadflax. Ported from plants/countries/uk-legumes.js.
#include "plants/directions.hpp"
#include "plants/flowers.hpp"
#include "plants/surfaces.hpp"
#include "table.hpp"

namespace treegen {
namespace {

using std::cos, std::max, std::pow, std::sin, std::sqrt;

// The planting angles here start along -Z, in the frame of an upright stem.
const Frame radial(up);

V3 at(const V3& base, double angle, double reach, double rise) {
  return base + radial(angle) * reach + up * rise;
}

struct Legumes {
  const Recipe& p;
  const Row& s;
  Surfaces draw;
  Random& random;
  bool is_picture;

  bool vetch = s.is("form", "vetchling");
  bool greater = s.is("form", "greaterTrefoil"), low = s.is("form", "trefoil");
  bool legume = vetch || greater || low;
  bool rattle = s.is("form", "rattle"), flax = s.is("form", "toadflax"), snap = s.is("form", "snapdragon");
  bool buds = p.variant == "buds" || p.variant == "young";
  bool fruit = p.variant == "dry" || p.variant == "ripe";
  bool faded = p.variant == "faded";
  double fade = p.variant == "dry" ? 0.92 : faded ? 0.39 : fruit ? 0.26 : 0;
  Colour leaf = Colour(p.leaf).lerp(Colour("#ba995d"), fade);
  Colour tips = Colour(p.tips).lerp(Colour("#edc5a0"), fade);
  Colour core{s.text("core")};
  Colour stem = leaf.lerp(Colour(rattle ? "#893f4a" : "#c6cf74"), rattle ? 0.58 : 0.23);
  Colour pod{vetch ? "#433424" : "#79542e"};
  double blade_length = s.number("bladeLength"), blade_width = s.number("bladeWidth");
  double size = s.number("size"), stature = s.number("stature");
  int flowers = int(s.number("count"));
  // Keep slender stalks visible on projected cards, including reduced views of the mesh.
  double line = is_picture ? 2.25 * s.number("spread") / p.resolution : 0;
  double girth = max(line, low ? 0.005 : snap ? 0.0027 : 0.0036);

  double vary(double range = 0.46) { return 1 + range * (random() - 0.5) * p.variation; }

  void compound(const V3& node, double a, double scale, const Colour& colour);
  void pea(const V3& base, double a, double r, bool closed, bool seeded, double age);
  void cluster(const V3& node, double a, double scale, const Colour& colour, bool lateral, bool older);
  void lip(const V3& node, double a, double t);
  void grow();
};

void Legumes::compound(const V3& node, double a, double scale, const Colour& colour) {
  const double len = blade_length * scale, width = blade_width * scale;
  const V3 joint = at(node, a, len * 0.56, len * 0.37);
  const double stalk = max(0.024 * len, line * 0.68);
  draw.tube(node, joint, stalk, stalk * 0.86, stem, 4);
  const BladeStyle shape{.shape = vetch ? 0.78 : 0.47, .fold = 0.24,
                         .flare = vetch ? -0.27 : 0.64, .ripple = 0.05, .rows = 9,
                         .tip_colour = colour * 1.18};
  for (int side : {-1, 1}) {
    // Lotus has a displaced basal pair. Vetchling has leafy stipules here.
    auto basal = shape;
    basal.flare = vetch ? -1.34 : 0.28;
    basal.torsion = side * 0.5;
    draw.blade(node, up, radial(a + side * 1.42), len * 0.62, width * 0.82, 0.24 * len, 0.08 * len, colour, basal);
    auto leaflet = shape;
    leaflet.torsion = side * 0.57;
    const double rise = len * (0.07 + 0.52 * random());
    draw.blade(joint, up, radial(a + side * (vetch ? 0.69 : 1.16)), len * 0.93, width, rise, 0.14 * len,
               colour, leaflet);
  }
  if (vetch) {
    V3 last = joint;
    for (int i = 1; i <= 16; ++i) {
      const double t = i / 16.0;
      V3 end = at(joint, a, len * (0.91 * t + 0.16 * sin(9 * t)), len * (0.48 * t + 0.19 * (1 - cos(9 * t))));
      end += radial(a + PI / 2) * (0.22 * len * t);
      draw.tube(last, end, 0.00084, 0.00071, stem, 3);
      last = end;
    }
  } else {
    const V3 foot = at(joint, a, len * 0.07, len * 0.04);
    draw.tube(joint, foot, stalk * 0.83, stalk * 0.68, stem, 4);
    const double rise = len * 0.34 * vary();
    draw.blade(foot, up, radial(a), len, width, rise, len * 0.12, colour, shape);
  }
}

void Legumes::pea(const V3& base, double a, double r, bool closed, bool seeded, double age) {
  const double reach = greater ? 0.71 : low ? 0.56 : 0.32;
  const double lift = vetch ? 0.18 : 0.28 + 0.39 * (1 - age);
  const V3 cup = at(base, a, r * reach, r * lift);
  draw.tube(base, cup, r * 0.07, r * 0.17, stem, 5);
  if (seeded) {
    const V3 end = at(cup, a, r * (vetch ? 1.65 : 1.75), r * (vetch ? -1.4 : 0.57 + 0.74 * sin(3 * a)));
    draw.bead(cup.lerp(end, 0.48), (end - cup).normalized(), r * (vetch ? 0.16 : 0.081), cup.distanceTo(end) * 0.51,
              pod, 7, 6);
    return;
  }
  const V3 axis = (cup - base).normalized();
  if (greater || low) {
    const Frame around(axis);
    for (int i = 0; i < 5; ++i)
      draw.blade(cup, axis, around(i * 2 * PI / 5), (greater ? 0.33 : 0.17) * r, 0.079 * r,
                 (greater ? 0.07 : 0.24) * r, 0.095 * r, leaf, {.flare = -1, .rows = 4, .cols = 2});
  }
  if (closed) {
    draw.bead(cup + axis * (0.24 * r), axis, 0.21 * r, 0.39 * r, low ? core : stem.lerp(tips, 0.36), 6, 4, "lemon");
    return;
  }
  // Erect standard, folded lateral wings and the boat-shaped keel between them.
  const Colour warm = low ? tips.lerp(core, 0.66 * age) : tips;
  const V3 dir = radial(a);
  BladeStyle wing{.panel = 1, .shape = 0.36, .flare = 0.72, .rows = 9,
                  .cols = 4, .tip_colour = tips};
  auto standard = wing;
  standard.cols = 8;
  standard.fold = 0.42;
  standard.ripple = 0.06;
  standard.notch = 0.062;
  draw.blade(cup, dir, up, r * 0.91, r * 0.48, -0.18 * r, -0.14 * r, warm.lerp(core, 0.42), standard);
  for (int side : {-1, 1}) {
    wing.torsion = side * 1.36;
    draw.blade(cup, up, radial(a + side * 0.24), 0.78 * r, 0.23 * r, 0.11 * r, 0.08 * r, warm, wing);
  }
  draw.bead(at(cup, a, 0.43 * r, 0.018 * r), dir, 0.163 * r, 0.465 * r, warm.lerp(core, 0.43), 7, 5);
}

void Legumes::cluster(const V3& node, double a, double scale, const Colour& colour, bool lateral, bool older) {
  // Leafy side shoots lift the axillary flower stalks clear of the runners.
  V3 fork = node;
  if (lateral) {
    const double reach = p.spread * 0.16 * vary();
    const double rise = 0.12 * vary();
    fork = at(node, a, reach, rise);
    draw.tube(node, fork, girth, girth * 0.71, stem, 5);
    compound(fork, a + 1.14, scale * 0.82, colour);
  }
  const double reach = p.spread * 0.121 * vary();
  const double height = 1 - stature - size * (vetch ? 4.1 : 1.12);
  const double lift = lateral ? vary() : 1;
  const V3 top = at(fork, a, reach, height * lift);
  const V3 elbow = fork.lerp(top, 0.49) + radial(a) * (0.027 * vary());
  const double width = max(line, girth * 0.59);
  draw.tube(fork, elbow, width, width, stem, 5);
  draw.tube(elbow, top, width, width * 0.91, stem, 5);
  const double rise = size * (vetch ? 3.24 : 0.16);
  draw.tube(top, top + up * rise, 0.16 * size, 0.07 * size, stem, 5);
  const int total = flowers - int(std::floor(random() * (greater ? 3 : 2)));
  for (int i = 0; i < total; ++i) {
    const double t = double(i) / total;
    // A tight spiral in Medicago, two loose ranks in Lathyrus, a ring in Lotus.
    const double offset = vetch ? (i % 2 ? 0.89 : -0.89) + 0.41 * t : 2 * PI * t;
    const double angle = a + offset + 0.18 * random();
    const bool seeded = fruit || (!buds && older && faded);
    const double radius = size * vary();
    pea(top + up * (rise * t), angle, radius, buds || (i == total - 1 && !low), seeded, 1 - t);
  }
}

void Legumes::lip(const V3& node, double a, double t) {
  const double r = size * (1 - 0.35 * pow(t, 4)) * vary(0.28);
  const V3 dir = radial(a);
  const bool seeded = fruit || (faded && t < 0.53);
  const V3 base = at(node, a, r * (flax ? 0.51 : 0.29), r * 0.29);
  draw.tube(node, base, 0.075 * r, 0.105 * r, stem, 5);
  const Colour calyx = rattle ? leaf.lerp(Colour("#e1d38a"), seeded ? 0.68 : 0.3) : leaf;
  draw.blade(node, up, dir, r * (rattle ? 0.86 : 0.51), r * (rattle ? 0.41 : 0.13),
             r * (rattle ? 0.9 : 0.36), -0.17 * r, calyx,
             {.serration = rattle ? 0.29 : 0, .shape = 0.55, .fold = 0.49, .flare = -1.1, .rows = rattle ? 12 : 5});
  draw.bead(base, up, r * (rattle ? 0.32 : 0.17), r * (rattle ? 0.45 : 0.21), calyx, 10, 7, "cone");
  if (rattle) {
    for (int i = 0; i < 4; ++i)
      draw.blade(base, up, radial(a + i * PI / 2), 0.21 * r, 0.15 * r, 0.63 * r, -0.22 * r, calyx,
                 {.flare = -1.1, .rows = 6, .cols = 2, .tip_colour = stem});
  }
  if (seeded || buds || t > 0.75) {
    const V3 axis = (dir * 0.47 + up).normalized();
    const Colour colour = seeded ? Colour("#b39159") : leaf.lerp(tips, 0.54 * (1 - t));
    draw.bead(base + axis * (0.31 * r), axis, 0.218 * r, 0.36 * r, colour, 7, 5, "lemon");
    return;
  }
  const V3 mouth = at(base, a, r * (rattle ? 0.35 : 0.57), r * (rattle ? 0.69 : 0.35));
  const Colour colour = snap ? tips.lerp(Colour("#ffbfda"), 0.91 - t) : tips;
  draw.tube(base, mouth, r * 0.14, r * 0.24, colour, 8);
  if (flax) {
    const V3 heel = at(base, a, -0.08 * r, -0.68 * r);
    draw.tube(base, heel, 0.139 * r, 0.071 * r, colour, 6);
    draw.tube(heel, at(heel, a, -0.18 * r, -0.57 * r), 0.071 * r, 0.014 * r, colour, 6);
  }
  BladeStyle petal{.panel = 1, .shape = 0.37, .flare = 0.64, .ripple = 0.088, .rows = 9, .cols = 6};
  if (rattle) {
    petal.fold = -0.69;
    draw.blade(mouth, up, dir, 0.54 * r, 0.21 * r, 0.07 * r, 0.24 * r, colour, petal);
    for (int side : {-1, 1})
      draw.bead(at(mouth, a + side * 0.21, 0.47 * r, 0.128 * r), up, 0.047 * r, 0.068 * r, core, 5, 3);
  } else {
    draw.bead(mouth.lerp(base, 0.32), (mouth - base).normalized(), 0.305 * r, 0.414 * r, colour, 12, 8, "pear");
    // Paired ridges rise from the lower lip to close the throat.
    petal.fold = -0.53;
    petal.tip_colour = colour * 1.14;
    for (int side : {-1, 1}) {
      petal.torsion = side * 0.63;
      draw.blade(mouth, up, radial(a + side * 0.48), 0.48 * r, 0.28 * r, 0.49 * r, 0.185 * r, colour, petal);
      const V3 ridge = at(mouth, a + side * 0.42, 0.23 * r, -0.019 * r);
      draw.bead(ridge, dir, 0.132 * r, 0.2 * r, snap ? colour.lerp(core, 0.5) : core, 9, 6);
    }
  }
  petal.fold = 0.27;
  petal.tip_colour = colour * 1.16;
  for (int side : {-1, 0, 1}) {
    petal.torsion = side * 0.61;
    draw.blade(mouth, up, radial(a + side * 0.66), r * (rattle ? 0.39 : 0.56), r * (rattle ? 0.18 : 0.22),
               r * (side ? -0.14 : -0.33), -0.038 * r, colour, petal);
  }
}

void Legumes::grow() {
  const double density = p.density * (p.variant == "sparse" ? 0.5 : p.variant == "peak" ? 1.4 : 1);
  const int count = density ? max(1, int(rounded(s.number("stems") * density))) : 0;
  const double phase = random() * 2 * PI;
  const double wind = p.variant == "windswept" ? 0.18 * p.spread : 0;
  const bool trailing = low;
  const int nodes = legume ? 10 : flax ? 39 : snap ? 29 : 8;
  const double crown = legume ? 1 : rattle ? 0.69 : snap ? 0.68 : 0.73;
  for (int i = 0; i < count; ++i) {
    const double a = phase + turn * i + 0.34 * random();
    const double spread = p.spread * sqrt((i + 0.08) / count) * (wind ? 0.8 : 1);
    const double height = stature * (i ? 0.61 + 0.37 * random() : 1);
    const double bend = p.spread * (random() - 0.5) * (vetch ? 0.39 : 0.24);
    const double extension = vary(0.61);
    const auto point = [&](double t) {
      const double reach = trailing ? 0.04 + 0.53 * extension * sin(1.86 * t) + 0.05 * sin(8 * t + a)
                                    : 0.23 + 0.32 * t;
      V3 pos = radial(a) * (spread * reach);
      pos += radial(a + PI / 2) * (bend * sin(PI * t * (vetch ? 3 : 1)));
      pos.y = height * (trailing ? 0.17 * t + 0.83 * pow(t, 1.3 + 0.84 * extension) : t);
      pos.x += p.lean * pos.y + wind * t * t;
      return pos;
    };
    V3 last = point(0);
    for (int j = 1; j <= nodes; ++j) {
      const double t = double(j) / nodes;
      const V3 node = point(t * crown);
      const bool paired = rattle || (snap && t < 0.54);
      const double angle = a + j * (paired ? PI / 2 : turn) + 0.32 * random();
      const double scale = (1.07 - 0.38 * square(t)) * vary();
      const Colour colour = leaf * vary(0.75);
      draw.tube(last, node, girth, girth, stem, rattle ? 4 : 6);
      last = node;
      if (legume) {
        compound(node, angle, scale, colour);
        if (j == nodes || j == 7 || j == 4) cluster(node, angle, scale, colour, j != nodes, j == 4);
      } else {
        const double len = blade_length * scale;
        for (int k = 0; k < (paired ? 2 : 1); ++k) {
          const double rise = len * (0.04 + t * 0.73 + 0.25 * (random() - 0.5));
          const double twist = random() - 0.5;
          draw.blade(node, up, radial(angle + k * PI), len * (1 - 0.36 * t), blade_width * scale, rise,
                     0.14 * len, colour, {.serration = rattle ? 0.22 : 0, .shape = flax ? 0.43 : 0.67,
                     .flare = rattle ? -0.93 : 0, .rows = rattle ? 18 : 8, .cols = flax ? 2 : 4, .torsion = twist});
        }
      }
    }
    if (legume) continue;
    for (int j = 0; j < flowers; ++j) {
      const double t = double(j) / (flowers - 1);
      const V3 node = point(crown + t * (1 - crown));
      const double width = girth * (1 - 0.55 * t);
      if (j) draw.tube(last, node, width, width, stem, 5);
      last = node;
      const double angle = a + j * (rattle ? 0.21 : turn) + 0.26 * random();
      lip(node, angle, t);
      if (rattle) lip(node, angle + PI, t);
    }
  }
}

}  // namespace

void drawUkLegumes(const Recipe& p, const Row& s, Sink& sink, Random& random, bool is_picture) {
  Legumes{p, s, Surfaces(sink, p), random, is_picture}.grow();
}

}  // namespace treegen
