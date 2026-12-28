// Asparagus, horseradish, rhubarb, thistles, flax and scorzonera. Ported from plants/countries/uk-allotment.js.
#include "plants/directions.hpp"
#include "plants/flowers.hpp"
#include "plants/surfaces.hpp"
#include "table.hpp"

namespace treegen {
namespace {

using std::cos, std::max, std::min, std::pow, std::sin, std::sqrt;

const Frame radial(up);

V3 at(const V3& base, double angle, double reach, double rise = 0) {
  return base + radial(angle) * reach + up * rise;
}

// Attach fine side shoots to the actual segmented stem, even on bends.
struct StemPath {
  std::array<V3, 13> nodes;

  V3 point(double t) const {
    const int j = min(11, int(std::floor(t * 12)));
    return nodes[j].lerp(nodes[j + 1], t * 12 - j);
  }
};

struct Allotment {
  const Recipe& p;
  const Row& s;
  Surfaces draw;
  Random& random;
  bool is_picture;

  bool asparagus = s.is("form", "asparagus"), flax = s.is("form", "flax");
  bool rhubarb = s.is("form", "rhubarb"), radish = s.is("form", "horseradish");
  bool cardoon = s.is("form", "cardoon"), cynara = cardoon || s.is("form", "artichoke");
  bool young = p.variant == "young", closed = young || p.variant == "buds";
  bool ripe = p.variant == "ripe", dry = p.variant == "dry", spent = ripe || dry;
  double fade = dry ? 0.96 : p.variant == "faded" ? 0.48 : ripe ? 0.16 : 0;
  Colour leaf = Colour(p.leaf).lerp(Colour("#b18a4a"), fade);
  Colour stalk = leaf.lerp(Colour("#d6db97"), 0.26);
  Colour tips = Colour(p.tips).lerp(Colour("#d9b77c"), fade);
  Colour core = Colour(s.text("core")).lerp(Colour("#a37d4a"), fade);
  Colour straw{"#ecdcac"};
  double blade_length = s.number("bladeLength"), blade_width = s.number("bladeWidth");
  int florets = int(s.number("count"));
  double size = s.number("size");
  double density = p.density * (p.variant == "sparse" ? 0.5 : 1);
  // Keep a connected silhouette on low-resolution projected cards.
  double line = is_picture ? 2.25 * s.number("spread") / (p.resolution - 8) : 0;
  double radius = rhubarb ? 0.016 : cynara ? 0.012 : asparagus && young ? 0.009 : flax ? 0.0017 : 0.0046;

  double vary(double range = 0.48) { return 1 + (random() - 0.5) * p.variation * range; }
  void stem(const V3& from, const V3& to, double base, double tip) {
    draw.tube(from, to, max(line, base), max(line, tip), stalk, 5);
  }

  void asparagusShoot(const StemPath& path, double a);
  void rhubarbBlade(const V3& foot, double a, double length, double width, double rise, const Colour& colour);
  void foliage(const V3& node, double a, double scale, double upright, bool basal = false);
  void spray(const V3& base, const V3& end, double a);
  void globe(const V3& base, double a, double r, bool bud);
  void smallHead(const V3& base, double a, double r, bool bud);
  void branches(const StemPath& path, double a);
  void grow();
};

void Allotment::asparagusShoot(const StemPath& path, double a) {
  if (young) {
    const Colour purple("#73455c");
    draw.bead(path.point(0.928), up, 0.009, 0.03, purple, 9, 6, "cone");
    for (int j = 0; j < 21; ++j) {
      const double t = 0.95 - 0.88 * square(j / 21.0);
      draw.blade(path.point(t), radial(a + turn * j), up, 0.023, 0.009, 0.009, 0.004, leaf,
                 {.shape = 0.88, .rows = 6, .tip_colour = purple});
    }
    return;
  }
  // Arching secondary sprays bear fascicles of short, fine cladodes.
  for (int j = 0; j < 16; ++j) {
    const double t = 0.24 + 0.049 * j, angle = a + turn * j;
    const V3 base = path.point(t);
    const double length = p.spread * (0.65 - 0.36 * t) * (1 - pow(t, 6)) * vary();
    const V3 elbow = at(base, angle, length * 0.51, 0.16 * (1 - t));
    const V3 end = at(elbow, angle + 0.16, length * 0.49, 0.012 - length * 0.34);
    stem(base, elbow, 0.0019, 0.0012);
    stem(elbow, end, 0.0012, 0.00045);
    for (int k = 0; k < 9; ++k) {
      const V3 node = k < 4 ? base.lerp(elbow, (k + 1) / 4.0) : elbow.lerp(end, (k - 3) / 5.0);
      const double b = angle + (k % 2 ? 1 : -1) * (0.53 + 0.7 * random());
      const double reach = (0.027 + length * 0.26) * vary();
      const double rise = (random() - 0.62) * 0.089;
      const V3 tip = at(node, b, reach, rise);
      draw.tube(node, tip, 0.00093, 0.0004, stalk, 3);
      const Colour green = leaf * vary(1.2);
      for (int m = 1; m <= 5; ++m) {
        const V3 joint = node.lerp(tip, m / 5.0);
        for (int n = -1; n <= 1; ++n) {
          const double len = blade_length * vary();
          const double lift = 0.014 * (random() - 0.86);
          draw.blade(joint, up, radial(b + n * 0.61), len, blade_width, lift, 0.002, green, {.rows = 2, .cols = 2});
        }
      }
      if (k != 7 || dry) continue;
      const V3 flower = at(node, b, 0.004, -0.012);
      draw.tube(node, flower, 0.0006, 0.0004, stalk, 4);
      if (ripe || closed) {
        draw.bead(flower, up, ripe ? max(0.005, line) : 0.002, 0.005, ripe ? core : stalk, 10, 6);
      } else {
        for (int m = 0; m < florets; ++m)
          draw.blade(flower, up, radial(b + m * PI / 3), 0.003, 0.0015, -size, -0.001, tips,
                     {.panel = 1, .flare = 0.7, .rows = 4, .cols = 2});
      }
    }
  }
}

// Seven ridges radiate from the petiole in one puckered sheet. The two rear lobes turn back around the basal sinus.
void Allotment::rhubarbBlade(const V3& foot, double a, double length, double width, double rise, const Colour& colour) {
  const V3 forward = radial(a), side = radial(a + PI / 2);
  const Colour rib("#c2cd80");
  constexpr int steps = 72;
  Sink& sink = draw.sink();
  for (int j = 0; j <= 10; ++j) {
    const double t = (j + 0.01) / 10.01;
    for (int i = 0; i <= steps; ++i) {
      const double u = 2.0 * i / steps - 1, angle = u * 2.76;
      const double vein = cos(3 * PI * u);
      const double scallop = 0.044 * cos(14 * PI * u) + 0.026 * sin(33 * PI * u);
      const double r = t * (1 - 0.78 * pow(u, 8)) * (0.96 + 0.04 * vein + scallop);
      const double x = r * sin(angle), y = r * cos(angle);
      V3 point = foot + forward * (length * (y + 0.32 * x * x)) + side * (width * x);
      point.y += rise * y + length * (0.16 * x * x + 0.46 * t * (1 - t) + 0.046 * t * vein +
                                      t * t * (0.056 * sin(34 * u + a) + scallop));
      Colour tint = colour * (0.83 + 0.14 * vein + 0.15 * t);
      if (i % 12 == 0) tint = tint.lerp(rib, 0.51 * (1 - t));
      sink.vertex(point * p.height, up, 0.625 + 0.105 * x, 0.625 + 0.105 * y, tint);
      if (i && j) draw.stitch(sink.count - 1, steps);
    }
  }
}

void Allotment::foliage(const V3& node, double a, double scale, double upright, bool basal) {
  const double length = blade_length * scale, width = blade_width * scale;
  const Colour colour = leaf * (vary(1.1) * (0.77 + 0.47 * upright));
  if (rhubarb) {
    const V3 foot = at(node, a, length * (0.86 - upright * 0.59), length * (0.56 + upright * 0.78));
    const Colour pink = Colour("#b22f43").lerp(stalk, fade);
    const V3 mid = node.lerp(foot, 0.6) + up * (length * 0.064);
    draw.tube(node, mid, 0.014 * scale, 0.012 * scale, pink, 10);
    draw.tube(mid, foot, 0.012 * scale, 0.009 * scale, pink.lerp(stalk, 0.31), 10);
    rhubarbBlade(foot, a, length, width, length * (upright * 0.91 - 0.5), colour);
    return;
  }
  const double reach = length * sqrt(1 - upright * upright), rise = length * upright;
  if (cynara) {
    // A pale curved rib carries forward-swept, toothed lobes on both sides.
    const auto rib = [&](double t) { return at(node, a, reach * t, rise * t + length * 0.72 * t * (1 - t)); };
    const int pairs = basal ? 8 : 5;
    for (int j = 0; j <= pairs; ++j) {
      const double t = double(j) / (pairs + 1);
      const V3 root = rib(t), next = rib(double(j + 1) / (pairs + 1));
      draw.tube(root, next, 0.009 * scale * (1 - t), 0.009 * scale * (1 - t - 0.8 / (pairs + 1)), stalk);
      if (!j) continue;
      const double span = width * pow(sin(PI * t), 0.68);
      for (int side : {-1, 1}) {
        const V3 dir = radial(a + side * (1.15 - 0.53 * t));
        draw.blade(root, up, dir, span * 1.13, span * (cardoon ? 0.39 : 0.52),
                   span * (0.13 + upright * 0.37 - 0.5 * t), span * 0.24, colour,
                   {.serration = cardoon ? 0.42 : 0.23, .shape = 0.62, .ripple = 0.23, .rows = 10, .phase = a + j});
      }
    }
    draw.blade(rib(0.81), up, radial(a), reach * 0.26, width * 0.43, rise * 0.23 - length * 0.13,
               length * 0.026, colour, {.serration = 0.24, .rows = 12});
    return;
  }
  V3 foot = node;
  if (radish && basal) {
    foot = at(node, a, reach * 0.17, length * 0.26);
    draw.tube(node, foot, 0.005, 0.003, stalk);
  }
  const double twist = random() - 0.5;
  draw.blade(foot, up, radial(a), reach, width, rise, length * (flax ? 0.04 : 0.14), colour,
             {.serration = radish ? 0.065 : 0, .shape = radish ? 0.46 : 0.76, .fold = 0.28,
              .flare = radish ? 0.28 : -0.74, .ripple = radish ? 0.25 : 0.07, .rows = radish ? 28 : flax ? 5 : 12,
              .cols = flax ? 2 : 6, .phase = a, .torsion = twist});
}

// Rhubarb bears a compound panicle of tiny six-tepalled flowers. Horseradish racemes continue past open crosses
// into a tip of buds.
void Allotment::spray(const V3& base, const V3& end, double a) {
  stem(base, end, rhubarb ? 0.003 : 0.0016, 0.0009);
  const double r = max(size, 0.68 * line);
  for (int j = 0; j < 14; ++j) {
    const double t = j / 13.0, b = a + j * turn;
    const V3 node = base.lerp(end, t);
    const V3 joint = at(node, b, (rhubarb ? 0.034 : 0.018) * (1 - 0.81 * t), spent && radish ? 0.024 : 0.014);
    draw.tube(node, joint, 0.001, 0.0006, stalk, 4);
    for (int k = 0; k < (rhubarb ? 5 : 1); ++k) {
      const double angle = b + k * turn;
      const V3 flower = rhubarb ? at(joint, angle, 0.004, (k - 2) * 0.003) : joint;
      if (rhubarb) draw.tube(joint, flower, 0.0005, 0.0003, stalk, 3);
      if (closed || j > 10 || spent) {
        const bool pod = spent && rhubarb;
        draw.bead(flower, radial(angle), r * (pod ? 1.08 : 0.61), r * (spent ? 0.38 : 0.54),
                  pod ? Colour("#b37d47") : spent || !closed ? stalk : leaf, pod ? 3 : 6, 3);
        continue;
      }
      const V3 axis = (radial(angle) + up * (0.45 + t)).normalized();
      const Frame around(axis);
      draw.bead(flower, axis, r * 0.28, r * 0.26, core, 5, 2);
      for (int m = 0; m < florets; ++m)
        draw.blade(flower, axis, around(angle + m * 2 * PI / florets), r, r * 0.46, r * (rhubarb ? 0.63 : 0.27),
                   -0.1 * r, tips, {.panel = 1, .shape = 0.48, .flare = 0.84, .rows = rhubarb ? 2 : 5, .cols = 2});
    }
  }
}

void Allotment::globe(const V3& base, double a, double r, bool bud) {
  const V3 centre = base + up * (0.78 * r);
  const Colour green = leaf.lerp(Colour(cardoon ? "#783d5a" : "#81a037"), 0.62 * (1 - fade));
  draw.bead(centre, up, 0.85 * r, 0.94 * r, green, 14, 9);
  // Overlapping ranks cup the receptacle. Cardoon phyllaries end in narrow divergent points, while the cultivar's
  // scales curl back over the bud.
  for (int j = 0; j < 48; ++j) {
    const double t = j / 47.0, angle = a + j * turn;
    const double ring = 0.84 * sin(0.42 + t * 1.78);
    const V3 foot = at(base, angle, ring * r, r * t * 1.28);
    const double reach = cardoon ? 1.13 - 0.88 * t : 0.52 - t * (bud ? 1.16 : 0.56);
    const Colour shade = green * vary(1.36);
    draw.blade(foot, radial(angle), up, r * (0.82 - 0.15 * t), r * (cardoon ? 0.26 : 0.38),
               reach * r, r * (cardoon ? 0.045 : 0.22), shade,
               {.shape = cardoon ? 0.93 : 0.56, .fold = -0.41, .flare = cardoon ? -1.18 : -0.32,
                .rows = 8, .tip_colour = cardoon ? straw : stalk});
  }
  if (bud) return;
  const V3 brush = centre + up * (0.72 * r);
  const Colour colour = spent ? Colour("#c2a06c") : tips;
  draw.bead(brush, up, r * 0.77, r * 0.51, colour, 14, 6);
  for (int j = 0; j < florets; ++j) {
    const double t = sqrt(double(j) / florets), angle = a + turn * j;
    const V3 foot = at(brush, angle, r * t * 0.71);
    const double rise = r * (1.12 - 0.27 * t * t) * vary();
    const Colour shade = colour * vary(1.4);
    draw.blade(foot, up, radial(angle + 0.35 * sin(j)), r * (0.09 + t * 0.43), r * 0.046, rise, 0.08 * r,
               shade, {.panel = 1, .rows = 4, .cols = 2, .tip_colour = spent ? straw : core});
  }
}

void Allotment::smallHead(const V3& base, double a, double r, bool bud) {
  const V3 axis = (radial(a) + up * ((flax ? 0.81 : 1.94) + random())).normalized();
  const Frame around(axis);
  const double depth = flax ? 0.36 : 1.03;
  const V3 face = base + axis * (depth * r);
  const bool capsule = spent && flax;
  draw.bead(base.lerp(face, 0.54), axis, r * 0.31, r * depth * 0.59, capsule ? core : leaf, 8, 5);
  for (int j = 0; j < (flax ? 5 : 13); ++j) {
    const double length = r * depth * vary();
    draw.blade(base, around(a + j * turn), axis, length, r * 0.16, r * 0.27, r * 0.17, stalk, {.rows = 5, .cols = 2});
  }
  if (bud || capsule) {
    draw.bead(face, axis, r * (capsule ? 0.31 : 0.22), r * (capsule ? 0.33 : 0.53),
              capsule ? Colour("#c39b59") : stalk, 15, 7, capsule ? "ribbed" : "cone");
    return;
  }
  draw.bead(face, axis, r * 0.22, r * 0.19, core, 12, 5);
  const int rays = spent ? florets * 3 : florets;
  const Colour colour = flax ? Colour("#ceddff") : core;
  const BladeStyle petal{.panel = 1, .notch = flax ? 0 : 0.048, .shape = flax ? 0.51 : 0.12,
                         .flare = flax ? 0.96 : 0.56, .rows = flax ? 12 : spent ? 4 : 8,
                         .cols = flax ? 8 : spent ? 2 : 4, .torsion = 0.21, .tip_colour = spent ? straw : tips};
  for (int j = 0; j < rays; ++j) {
    const V3 dir = around(a + j * (flax ? 2 * PI / 5 : turn));
    const double tier = flax ? 0 : double(j) / rays;
    if (flax) {
      const V3 stamen = face + dir * (r * 0.16) + axis * (r * 0.27);
      draw.tube(face, stamen, 0.00038, 0.00022, core, 4);
      draw.bead(stamen, axis, 0.00064, 0.0009, tips, 5, 3);
    }
    const double rise = spent ? 0.26 + tier : 0.24 + tier * 0.47;
    const double length = r * (1 - 0.79 * square(tier)) * vary(0.29);
    draw.blade(face, axis, dir, length, r * (flax ? 0.445 : spent ? 0.012 : 0.076), r * rise, -0.1 * r, colour, petal);
  }
}

void Allotment::branches(const StemPath& path, double a) {
  const int nodes = flax ? 33 : rhubarb ? 4 : 8;
  for (int j = 0; j < nodes; ++j) {
    const double t = double(j) / nodes;
    const double scale = (flax ? 1 - 0.43 * t : (cynara ? 0.97 : 0.63) * (1 - 0.77 * t)) * vary();
    const double upright = 0.24 + random() * 0.66;
    foliage(path.point(0.09 + t * (flax ? 0.82 : 0.71)), a + j * turn, scale, upright);
  }
  const int full_count = rhubarb ? 10 : radish ? 8 : cardoon ? 5 : flax ? 4 : 2;
  const int forks = max(1, int(rounded(full_count * min(1.0, density))));
  const double level = flax ? 0.77 : rhubarb ? 0.56 : radish ? 0.47 : 0.42;
  const V3 top = path.point(1);
  for (int j = 0; j <= forks; ++j) {
    const double t = double(j) / (forks + 1), angle = a + j * turn;
    const V3 node = path.point(level + (0.95 - level) * t);
    // The terminal head also draws a width, even though it sits directly on the stem.
    const double width = p.spread * (flax ? 0.31 : rhubarb ? 0.21 : 0.5) * (1 - 0.72 * t) * vary();
    V3 end = top, joint = path.point(0.89);
    if (j) {
      const double rise = (top.y - node.y) * (0.27 + 0.59 * random());
      end = at(node, angle, width, rise);
      joint = node.lerp(end, rhubarb ? 0.26 : 0.54) + radial(angle) * (0.26 * width);
      const double branch = rhubarb ? radius * 0.45 : radius;
      stem(node, joint, branch * 0.61, branch * 0.44);
      if (!radish && !rhubarb) {
        stem(joint, end, radius * 0.44, radius * 0.34);
        foliage(joint, angle, flax ? 0.48 : cynara ? 0.33 : 0.22, 0.42);
      }
    }
    const bool bud = closed || (!spent && j == forks);
    const double r = size * (j ? 0.8 : 1);
    if (rhubarb || radish) spray(joint, end, angle);
    else if (cynara) globe(end, angle, r, bud);
    else smallHead(end, angle, r, bud);
  }
}

void Allotment::grow() {
  const int count = density ? max(1, int(rounded(s.number("stems") * density))) : 0;
  const double phase = random() * 2 * PI;
  if (count && !asparagus && !flax) {
    const int leaves = max(5, int(rounded((rhubarb ? 10 : cynara ? 13 : 21) * min(1.3, density))));
    for (int i = 0; i < leaves; ++i) {
      const double t = double(i) / leaves, a = phase + i * turn;
      const V3 foot = at({}, a, 0.027 * (1 - t));
      const double scale = (1 - t * 0.19) * vary(0.32);
      foliage(foot, a, scale, 0.16 + 0.76 * t + 0.06 * sin(a * 3), true);
    }
  }
  const double base = flax ? 0.41 : asparagus ? 0.14 : 0.05;
  const double stature = s.number("stature");
  const double growth = young ? (asparagus ? 0.32 : 0.68) : 1;
  const double taper = asparagus && young ? 0.12 : rhubarb ? 0.91 : 0.63;
  const auto girth = [&](double t) { return radius * (1 - t * taper); };
  for (int i = 0; i < count; ++i) {
    const double a = phase + turn * i, spread = p.spread * sqrt(double(i) / count);
    const double height = stature * (i ? 0.74 + random() * 0.24 : 1) * growth;
    const double bend = (asparagus && !young ? 0.29 : 0.11) * (random() - 0.5) * p.variation;
    StemPath path;
    for (int j = 0; j <= 12; ++j) {
      const double t = j / 12.0;
      V3 node = at({}, a, spread * (base + t * (asparagus ? 0.095 : 0.22)), height * t);
      node += radial(a + PI / 2) * (bend * sin(PI * t));
      node.x += node.y * p.lean + (p.variant == "windswept" ? 0.21 * p.spread * t * t : 0);
      path.nodes[j] = node;
      if (j) stem(path.nodes[j - 1], node, girth((j - 1) / 12.0), girth(t));
    }
    if (asparagus) asparagusShoot(path, a);
    else branches(path, a);
  }
}

}  // namespace

void drawUkAllotment(const Recipe& p, const Row& s, Sink& sink, Random& random, bool is_picture) {
  Allotment{p, s, Surfaces(sink, p), random, is_picture}.grow();
}

}  // namespace treegen
