// Floating and submerged plants of UK ponds. Ported from plants/countries/uk-pond.js.
#include "plants/directions.hpp"
#include "plants/flowers.hpp"
#include "plants/surfaces.hpp"
#include "table.hpp"

namespace treegen {
namespace {

using std::cos, std::max, std::pow, std::sin, std::sqrt;

struct Pond {
  const Recipe& p;
  const Row& s;
  Random& random;
  Surfaces draw;
  double pixel;
  const Frame radial{up};

  const bool frog = s.is("form", "frogbit");
  const bool cup = s.is("form", "nuphar"), fringe = s.is("form", "fringeLily");
  const bool broad = s.is("form", "natans"), milfoil = s.is("form", "milfoil");
  const bool crisp = s.is("form", "crispus"), star = s.is("form", "starwort");
  const bool buds = p.variant == "buds" || p.variant == "young";
  const bool spent = p.variant == "dry" || p.variant == "ripe";
  const double fade = p.variant == "dry" ? 0.93 : p.variant == "faded" ? 0.51 : p.variant == "ripe" ? 0.25 : 0;
  const Colour leaf = Colour(p.leaf).lerp(Colour("#a78945"), fade);
  const Colour tips = Colour(p.tips).lerp(Colour("#d9b376"), fade);
  const Colour core = Colour(s.text("core")).lerp(Colour("#7a492a"), fade);
  const Colour stalk = leaf.lerp(Colour(milfoil || crisp ? "#b45947" : "#c3c970"), 0.47);
  const Colour blotch{"#662d41"};

  // Stature sets the waterline for floating leaves and the last leafy node on submerged shoots.
  const double stature = s.number("stature"), size = s.number("size");
  const double blade_length = s.number("bladeLength"), blade_width = s.number("bladeWidth");
  const int parts = int(s.number("count"));
  const double drift = p.lean + (p.variant == "windswept" ? p.spread * 0.13 : 0);
  const double line = (star ? 0.98 : 1.22) * s.number("spread") * pixel;

  double vary(double amount = 0.46) { return 1 + (random() - 0.5) * p.variation * amount; }

  V3 at(const V3& base, double a, double distance, double rise) const {
    return base + radial(a) * distance + up * rise;
  }

  void stem(const V3& base, const V3& end, double r, const Colour& colour) {
    draw.tube(base, end, max(line, r), max(line, 0.8 * r), colour, 5);
  }

  void stem(const V3& base, const V3& end, double r) { stem(base, end, r, stalk); }

  // Sweep from one side of the sinus to the other. The petiole joins at its inner end.
  void pad(const V3& base, double a, double scale) {
    const double length = blade_length * scale, width = blade_width * scale;
    const Colour colour = leaf * vary(0.86);
    const double slope = (random() - 0.5) * 0.35;
    const double extent = PI - (cup ? 0.15 : 0.065);
    const double offset = cup ? 0.46 : 0.28;
    const V3 forward = radial(a), side = radial(a + PI / 2);
    constexpr int steps = 80;
    Sink& sink = draw.sink();
    for (int j = 0; j <= 8; j++) {
      const double t = 0.002 + 0.998 * j / 8;
      for (int i = 0; i <= steps; i++) {
        const double angle = extent * (1 - 2.0 * i / steps);
        const double lobe = cos(10 * angle);
        const double edge = 1 + 0.02 * sin(9 * angle + a);
        const double x = sin(angle) * edge * t, z = (cos(angle) + offset) * edge * t;
        const double ripple = (fringe ? 0.082 : 0.03) * sin(angle * 7 + a);
        V3 pos = base + forward * (z * length) + side * (x * width);
        pos.y += length * (slope * x + t * (0.26 - 0.23 * t + ripple * t)) + pixel * 0.82 * z;
        const double vein = (i % 8 == 0 ? 0.22 : 0) * (1 - 0.67 * t);
        Colour shade = colour * (0.78 + 0.29 * t + 0.035 * lobe + vein + 0.07 * sin(6 * z + a));
        if (fringe && sin(18 * x + a) * cos(13 * z) > 0.74) shade = shade.lerp(blotch, 0.45);
        sink.vertex(pos * p.height, up, 0.625 + 0.1 * x, 0.6 + 0.085 * z, shade);
        if (i && j) draw.stitch(sink.count - 1, steps);
      }
    }
  }

  void waterFlower(const V3& base, double a, double r) {
    if (buds || spent) {
      draw.bead(base + up * (r * 0.37), up, 0.48 * r, 0.68 * r, spent ? stalk : leaf, 12, 8, "ribbed");
      if (cup && spent) draw.bead(base + up * r, up, 0.32 * r, 0.09 * r, core, 14);
      return;
    }
    for (int j = 0; j < parts; j++) {
      const double angle = a + j * 2 * PI / parts;
      if (!cup)
        draw.blade(base, up, radial(angle + PI / parts), r * 0.56, r * 0.12, -0.18 * r, 0.08 * r, stalk);
      const BladeStyle petal{.panel = 1, .serration = fringe ? 0.105 : 0.0, .shape = 0.48,
                             .fold = cup ? 0.47 : 0.24, .flare = 0.81, .ripple = cup ? 0.03 : 0.095,
                             .rows = fringe ? 48 : 17, .cols = 8, .phase = angle,
                             .torsion = 0.11 * sin(angle), .tip_colour = tips};
      draw.blade(base, up, radial(angle), r * (1 + 0.048 * sin(angle)), r * (frog ? 0.63 : cup ? 0.62 : 0.36),
                 r * (cup ? 1.04 : 0.26) * (1 + 0.12 * cos(3 * angle)), -r * (cup ? 0.33 : 0.09),
                 cup ? tips : core, petal);
    }
    const V3 centre = base + up * (r * (cup ? 0.58 : 0.08));
    if (cup) draw.bead(base + up * (0.28 * r), up, 0.32 * r, 0.32 * r, core, 16, 7);
    draw.bead(centre, up, 0.255 * r, 0.18 * r, core, 16, 6);
    for (int j = 0; j < (cup ? 28 : 9); j++) {
      const double b = a + turn * j;
      const V3 point = at(centre, b, r * (cup ? 0.39 : 0.18), r * (0.07 + 0.025 * cos(b)));
      const V3 axis = (radial(b) * 0.4 + up).normalized();
      draw.bead(point, axis, 0.057 * r, r * (cup ? 0.32 : 0.14), cup ? tips : core, 6, 4);
    }
    if (cup) {
      const V3 disk = centre + up * (0.17 * r);
      draw.bead(disk, up, 0.31 * r, 0.081 * r, tips, 24);
      for (int j = 0; j < 12; j++)
        draw.blade(disk + up * (0.081 * r), up, radial(a + j * PI / 6), 0.29 * r, 0.019 * r,
                   -0.045 * r, 0.013 * r, core, {.rows = 4, .cols = 2});
    }
  }

  void floating(const V3& root, double a, int i) {
    V3 joint = root;
    if (frog) {
      for (int j = 0; j < 7; j++) {
        const double length = 0.11 * vary();
        const double rise = -0.47 * (0.45 + 0.55 * random());
        draw.blade(joint, up, radial(a + j * turn), length, max(0.006, line * 0.61), rise, -0.1, stalk,
                   {.shape = 0.29, .cols = 2, .torsion = 0.42});
      }
    } else {
      joint = at(root, a + sin(i * 4), 0.14 * vary(), 0.28);
      joint.x += drift * joint.y;
      stem(root, joint, cup ? 0.014 : 0.009);
    }
    for (int j = 0; j < (frog ? 5 : 1); j++) {
      const double b = a + j * turn + sin(7 * i) * 1.1;
      const double reach = frog ? 0.21 * vary() : 0.23;
      const double rise = stature - joint.y + 0.05 * (random() - 0.5);
      V3 top = at(joint, b, reach, rise);
      top.x += drift * (top.y - joint.y);
      stem(joint, top, cup ? 0.011 : 0.007);
      const double scale = vary();
      pad(top, b, scale);
    }
    if (i % (cup ? 5 : fringe ? 3 : 2)) return;
    const V3 node = cup ? root : joint;
    for (int j = 0; j < (cup || frog ? 1 : 2); j++) {
      const double b = a + (cup ? 0.91 : PI) + j * 1.65;
      V3 point = at(node, b, frog ? 0.062 : 0.21, 0.89 - node.y - 0.08 * random() - 0.073 * j);
      point.x += drift * (point.y - node.y);
      stem(node, point, cup ? 0.015 : 0.009);
      waterFlower(point, b, size * (1 - 0.18 * j));
    }
  }

  void spike(const V3& top, double a) {
    const V3 base = at(top, a, 0.012, crisp ? 0.061 : 0.021);
    const V3 end = base + up * (size * (1 - 1.0 / parts));
    stem(top, base, 0.002);
    stem(base, end, 0.0022, buds ? leaf : milfoil ? stalk : core);
    for (int j = 0; j < parts; j++) {
      const double width = (milfoil ? 0.0038 : 0.0028) * (buds ? 0.61 : 1) * (1 - 0.23 * pow(double(j) / parts, 3));
      for (int k = 0; k < 4; k++) {
        const double b = a + j * 0.78 + k * PI / 2;
        const V3 point = at(base, b, width, size * j / parts);
        draw.bead(point, up, width, width * 1.15, buds ? stalk : spent ? core : tips, 8, 5);
        if (milfoil)
          draw.blade(point, up, radial(b), 0.003, 0.0014, 0.008, -0.002, stalk, {.rows = 4, .cols = 2});
        if (!buds && !spent && (!milfoil || j > 3))
          draw.bead(at(point, b, width * 0.79, width * 0.45), up, 0.44 * width, 0.58 * width, core, 5, 3);
      }
    }
  }

  // Each of the four leaves at a milfoil node has a midrib bearing paired,
  // threadlike pinnae, progressively shorter near its tip.
  void feather(const V3& node, double a, double length, double lift) {
    const V3 tip = at(node, a, length * cos(lift), length * sin(lift));
    draw.tube(node, tip, 0.00094, 0.00045, stalk, 4);
    for (int j = 0; j < 13; j++) {
      const double t = (j + 1) / 14.0;
      const V3 point = node.lerp(tip, t);
      const double span = blade_width * (1.1 - 0.68 * t * t) * vary();
      for (int side : {-1, 1})
        draw.blade(point, up, radial(a + side * (1.01 - 0.38 * t)), span, max(0.00072, line * 0.37),
                   span * (0.54 + lift), -0.09 * span, leaf,
                   {.shape = 0.27, .rows = 3, .cols = 1, .torsion = side * 0.7});
    }
  }

  void rosette(const V3& top, double a) {
    for (int j = 0; j < parts; j++) {
      for (double side : {0.0, PI}) {
        const double b = a + j * 1.36 + side;
        const double length = blade_length * (1 - j * 0.13) * vary() * (buds ? 0.73 : 1);
        const Colour colour = leaf * vary();
        draw.blade(top, up, radial(b), length, blade_width * length / blade_length, 0.016 * j + 0.023 * sin(b),
                   0.007 + pixel * 0.73, colour, {.shape = 0.61, .flare = 1.55, .rows = 9, .cols = 4});
        if (j == 2) {
          const V3 flower = at(top, b, 0.016, 0.027);
          draw.tube(top, flower, 0.002, 0.001, stalk, 4);
          draw.bead(flower, up, size, 0.008, buds ? leaf : spent ? core : tips, 9, 5);
        }
      }
    }
  }

  void floatingLeaves(const V3& top, const V3& last, double a) {
    for (int j = 0; j < 6; j++) {
      const double b = a + turn * j + 0.36 * random();
      const V3 node = top.lerp(last, j / 6.0);
      const V3 joint = at(node, b, 0.033 + 0.029 * random(), top.y - node.y - 0.005);
      stem(node, joint, 0.0016);
      const V3 base = at(joint, b, 0.008, 0.005 + 0.008 * (random() - 0.5));
      draw.tube(joint, base, 0.002, 0.002, stalk * 1.47);
      const double length = blade_length * vary();
      const double width = blade_width * vary();
      const Colour colour = leaf * vary();
      draw.blade(base, up, radial(b), length, width, (0.012 + 1.47 * pixel) * sin(b), 0.004 + 0.52 * pixel, colour,
                 {.shape = 0.55, .fold = 0.14, .flare = -0.61, .rows = 14, .cols = 8, .torsion = 0.19 * cos(b)});
    }
  }

  void shoot(const V3& root, double a, int i, bool branch = false) {
    const int nodes = branch ? 7 : star ? 6 : milfoil ? 15 : crisp ? 19 : 12;
    const double height = branch ? 0.33 : stature - random() * (broad ? 0.01 : star ? 0.034 : i ? 0.12 : 0);
    const double sway = p.spread * (star ? 0.102 : 0.14) * vary();
    const double bend = random() * PI;
    V3 prev = root, last;
    for (int j = 1; j <= nodes; j++) {
      const double t = double(j) / nodes;
      V3 node = at(root, a, p.spread * (branch ? 0.36 : 0.061) * t, height * t);
      node += radial(a + bend) * (sway * sin(5 * t) * (1 - 0.76 * t));
      node.x += drift * height * t;
      stem(prev, node, star ? 0.006 : 0.0023);
      last = prev;
      prev = node;
      if (milfoil) {
        for (int k = 0; k < 4; k++) {
          const double length = blade_length * vary();
          const double lift = 0.1 + 0.82 * pow(t, 4) + 0.21 * random();
          feather(node, a + 0.51 * j + k * PI / 2, length, lift);
        }
      } else if (star && j < nodes) {
        for (double side : {0.0, PI})
          draw.blade(node, up, radial(a + j * PI / 2 + side), 0.123, 0.013, 0.045 + 0.027 * sin(j), 0.025, leaf,
                     {.shape = 0.42, .cols = 2});
      } else if (crisp || (broad && j < nodes - 2)) {
        if (crisp && !branch && j == 9) shoot(node, a + PI, i, true);
        const double b = a + PI * j + 0.15 * j + random() * 0.32;
        const double length = blade_length * vary() * (crisp ? 1 - 0.49 * pow(t, 4) : 1.63);
        const Colour colour = leaf * vary();
        const double torsion = vary() * sin(j);
        draw.blade(node, up, radial(b), length, crisp ? blade_width : max(0.0022, line * 0.9),
                   length * (0.1 + (crisp ? 0.34 : 0.61) * t), length * 0.14, colour,
                   {.serration = crisp ? 0.1 : 0.0, .shape = crisp ? 0.24 : 0.4, .ripple = crisp ? 0.81 : 0.0,
                    .rows = crisp ? 38 : 9, .cols = crisp ? 6 : 2, .phase = double(j), .torsion = torsion});
      }
    }
    if (branch) {
      // Short overlapping leaves enclose the axillary overwintering bud.
      if (spent || p.variant == "faded")
        for (int j = 0; j < 7; j++)
          draw.blade(prev, up, radial(a + j * turn), 0.012, 0.006, 0.034, -0.009, core, {.serration = 0.22});
    } else if (star) {
      rosette(prev, a);
    } else {
      if (broad) floatingLeaves(prev, last, a);
      spike(prev, a);
    }
  }

  void grow() {
    const double density = p.density * (p.variant == "sparse" ? 0.5 : p.variant == "peak" ? 1.32 : 1);
    const int count = density ? max(1, int(rounded(s.number("stems") * density))) : 0;
    const double phase = random() * 2 * PI;
    const bool upright = broad || milfoil || crisp || star;
    const double extent = star ? 0.68 : upright || frog ? 0.51 : 0.36;
    std::vector<V3> runners;
    for (int i = 0; i < count; i++) {
      const double a = phase + turn * i + 0.24 * random();
      const double reach = p.spread * sqrt((i + 0.14) / count) * extent;
      V3 root = radial(a) * reach;
      if (upright) {
        shoot(root, a, i);
        continue;
      }
      // Frogbit stolons link rosettes just under the surface.
      // The rooted lilies spread along the bottom instead.
      if (frog) {
        root.y = 0.49;
        root.x += drift * root.y;
      }
      if (!runners.empty()) {
        V3 nearest = runners.front();
        for (const V3& runner : runners)
          if ((root - runner).lengthSq() <= (root - nearest).lengthSq()) nearest = runner;
        V3 mid = nearest.lerp(root, 0.5) + radial(a + 1.1) * 0.072;
        mid.y += 0.037 * sin(a);
        const double radius = cup ? 0.036 : 0.009;
        stem(nearest, mid, radius);
        stem(mid, root, radius);
        draw.bead(root, up, radius * 1.36, radius, stalk, 8);
      }
      runners.push_back(root);
      floating(root, a, i);
    }
  }
};

}  // namespace

void drawUkPond(const Recipe& p, const Row& s, Sink& sink, Random& random, bool is_picture) {
  // Keep fine stalks continuous when rasterising the 64px tiles.
  const double pixel = is_picture ? 2 / (p.resolution - 8) : 0;
  Pond{p, s, random, Surfaces(sink, p), pixel}.grow();
}

}  // namespace treegen
