// Flowering spikes, sprays and tassels of the wildlife farm. Ported from plants/countries/uk-towers.js.
#include "plants/directions.hpp"
#include "plants/flowers.hpp"
#include "plants/surfaces.hpp"
#include "table.hpp"

namespace treegen {
namespace {

using std::cos, std::max, std::pow, std::sin, std::sqrt;

const Frame radial(up);

V3 move(const V3& base, const V3& dir, double reach, double rise = 0) {
  return base + dir * reach + up * rise;
}

// The same bent stem supports the leaves, branches and flowers at their respective heights.
struct Stem {
  const Recipe& p;
  double angle, spread, height, bend;
  bool tassels;
  V3 dir = radial(angle), side = radial(angle + PI / 2);

  V3 operator()(double t) const {
    const double reach = spread * (0.14 + (tassels ? 0.19 : 0.43) * t + 0.086 * sin(t * PI));
    V3 point = dir * reach;
    point.y = height * t;
    point += side * (bend * (sin(t * PI) + 0.44 * sin(t * 6.5)));
    point.x += p.lean * point.y;
    if (p.variant == "windswept") point.x += (0.22 * p.spread - 0.28 * point.x) * t * t;
    return point;
  }
};

struct Towers {
  const Recipe& p;
  const Row& s;
  Surfaces draw;
  Random& random;
  double minimum;

  bool burnet = s.is("form", "burnet"), salad = p.species == "Salad Burnet";
  bool bistort = s.is("form", "bistort"), pink = p.species == "Bistort";
  bool figwort = s.is("form", "figwort"), water = p.species == "Water Figwort";
  bool loose = s.is("form", "loosestrife");
  bool tassels = s.is("form", "amaranth"), sorrel = s.is("form", "sorrel");
  bool buds = p.variant == "buds" || p.variant == "young", dry = p.variant == "dry";
  int count = int(s.number("count"));
  double size = s.number("size"), stature = s.number("stature");
  double blade_length = s.number("bladeLength"), blade_width = s.number("bladeWidth");
  double abundance = p.variant == "sparse" ? 0.5 : p.variant == "peak" ? 1.45 : 1;
  double fade = dry ? 0.93 : p.variant == "faded" ? 0.48 : 0;
  Colour leaf = Colour(p.leaf).lerp(Colour("#b49758"), fade);
  Colour tips = Colour(p.tips).lerp(Colour("#d4a270"), fade);
  Colour core = Colour(s.text("core")).lerp(Colour("#865431"), fade);
  Colour stalk = leaf.lerp(Colour(tassels || sorrel || loose || water || burnet ? "#9c394a" : "#c1cf7c"),
                           sorrel || tassels ? 0.62 : 0.29);

  double vary(double amount = 0.52) { return 1 + (random() - 0.5) * amount * p.variation; }

  void stem(const V3& a, const V3& b, double width, double end, int sides = 5) {
    draw.tube(a, b, max(minimum, width), max(minimum, end), stalk, sides);
  }
  void foliage(const V3& base, double a, double scale, double slope);
  void head(const V3& base, double a, double scale);
  void sorrelFlower(const V3& base, const V3& face, const V3& side, double r, bool fruit, const Colour& colour);
  void figwortFlower(const V3& base, const V3& face, double direction, double r, const Colour& colour);
  void loosestrifeFlower(const V3& base, const V3& face, double angle, double r, const Colour& colour);
  void tiers(const Stem& path);
  void tassel(const V3& base, double a, double scale);
  void branches(const Stem& path, double width);
  void grow();
};

void Towers::foliage(const V3& base, double a, double scale, double slope) {
  const double length = blade_length * scale, width = blade_width * scale;
  const V3 dir = radial(a);
  const Colour colour = leaf * vary(1.15);
  const double rise = length * (slope + 0.54 * random() - fade * 0.17);
  if (sorrel) {
    const V3 petiole = move(base, dir, length, rise);
    stem(base, petiole, 0.004, 0.0025);
    draw.fanLeaf(petiole, dir, colour);
    return;
  }
  if (burnet) {
    const V3 end = move(base, dir, length * 0.8, rise);
    draw.tube(base, end, max(0.002, minimum * 0.54), max(0.0007, minimum * 0.36), leaf, 4);
    const int pairs = salad ? 6 : 4;
    for (int j = 0; j <= pairs; ++j) {
      const double t = 1 - 0.82 * j / pairs;
      const V3 point = base.lerp(end, t);
      for (int sign = j ? -1 : 0; sign <= 1; sign += 2) {
        const double span = (salad ? 0.169 : 0.262) * length * (0.7 + t * 0.36) * vary();
        const double lift = span * (0.13 + 0.58 * random());
        const double twist = 2 * random() - 1;
        draw.blade(point, up, radial(a + sign * (1.42 - 0.44 * t)), span, width * (0.82 + 0.21 * t),
                   lift, span * 0.15, colour,
                   {.serration = 0.19, .shape = salad ? 0.39 : 0.55, .rows = 12, .cols = 3, .phase = a,
                    .torsion = twist});
      }
    }
    return;
  }
  const double petiole = tassels || (pink && base.y < 0.23) ? 0.47 : figwort ? 0.19 : 0;
  const V3 root = move(base, dir, length * petiole, rise * petiole);
  if (petiole) stem(base, root, 0.003, 0.0016);
  if (water || (bistort && !pink))
    for (int side : {-1, 1})
      draw.blade(root, up, radial(a + side * 2.22), width * 0.67, width * 0.42, width * 0.21, 0.003, colour,
                 {.serration = water ? 0.12 : 0, .shape = 0.42, .rows = 6, .cols = 2});
  const double arch = length * (loose ? 0.1 : 0.21);
  const double twist = 1.65 * (random() - 0.5);
  draw.blade(root, up, dir, length, width, rise, arch, colour,
             {.serration = figwort ? (water ? 0.084 : 0.16) : 0,
              .shape = water ? 0.46 : 0.7,
              .flare = -0.64,
              .ripple = loose ? 0.04 : 0.16,
              .rows = figwort ? 18 : 10,
              .cols = loose ? 2 : 4,
              .phase = a,
              .torsion = twist});
  if (scale > 0.62 && !loose)
    draw.blade(root, up, dir, length, width * 0.037, rise, arch + 0.013 * width, colour * 1.58,
               {.shape = 0.31, .flare = -1.2, .rows = 10, .cols = 2});
}

// A spiral of florets around a continuous receptacle. Great burnet has four petal-like sepals,
// bistort five tepals and a brush of pale stamens.
void Towers::head(const V3& base, double a, double scale) {
  const double r = max(minimum * 1.75, size * scale * (buds ? 0.72 : 1));
  const double length = (1 - stature) * scale * (buds ? 0.64 : 1);
  const V3 axis = move(up, radial(a + sin(a * 4)), 0.19 * vary(1.89)).normalized();
  const Frame around(axis);
  const V3 centre = move(base, axis, length * 0.5);
  const Colour colour = buds || salad ? leaf.lerp(stalk, 0.27) : tips;
  draw.bead(centre, axis, 0.82 * r, length * 0.51, colour * 0.68, 9, 7);
  const int florets = int(rounded(count * scale));
  for (int j = 0; j < florets; ++j) {
    const double t = (j + 0.5) / florets;
    const V3 side = around(a + j * turn + 0.28 * sin(j + a));
    const double radius = r * sqrt(1 - pow(2 * t - 1, salad ? 2 : 6));
    const V3 point = move(base, axis, length * t) + side * (radius * 0.7);
    const V3 face = move(side, axis, (t - 0.44) * 1.35).normalized();
    const double span = r * 0.35 * vary();
    const Colour shade = colour * vary(1.34);
    draw.bead(point, face, span, span * 1.24, shade, 5, 3);
    if (buds || dry) continue;
    const V3 end = move(point, face, span);
    const Frame around_face(face);
    if (salad) {
      for (int k = 0; k < 4; ++k) {
        const V3 dir = around_face(k * PI / 2);
        if (t > 0.64) {
          draw.blade(end, face, dir, span, span * 0.39, 1.37 * span, -0.28 * span, tips,
                     {.panel = 1, .rows = 3, .cols = 2});
        } else if (t < 0.38) {
          const V3 anther = move(end, dir, span, -span * (1.7 + 0.45 * sin(j + k)));
          draw.tube(end, anther, 0.00051, 0.00037, core, 3);
          draw.bead(anther, up, 0.0009, 0.0014, core, 4, 2);
        }
      }
    } else if (!bistort || t < 0.83) {
      const int lobes = bistort ? 5 : 4;
      for (int k = 0; k < lobes; ++k) {
        const V3 dir = around_face(k * 2 * PI / lobes);
        draw.blade(end, face, dir, span * 0.85, span * 0.44, 0.59 * span, -0.12 * span, shade,
                   {.panel = 1, .shape = 0.47, .rows = 3, .cols = 2});
        if (k % 2) {
          const V3 tip = move(end, face, span * (pink ? 1.7 : 0.92)) + dir * (0.41 * span);
          draw.tube(end, tip, 0.096 * span, 0.067 * span, core, 3);
          draw.bead(tip, face, 0.147 * span, 0.184 * span, core, 4, 2);
        }
      }
    }
  }
}

void Towers::sorrelFlower(const V3& base, const V3& face, const V3& side, double r, bool fruit, const Colour& colour) {
  if (fruit) {
    draw.bead(base, side, r, 0.16 * r, core, 10, 4);
    draw.bead(base, side, r * 0.52, 0.33 * r, stalk, 7, 4);
    return;
  }
  const Frame around(face);
  for (int k = 0; k < 4; ++k) {
    const V3 dir = around(k * PI / 2);
    draw.blade(base, face, dir, 0.57 * r, 0.31 * r, 0.44 * r, -0.17 * r, colour,
               {.panel = 1, .shape = 0.46, .rows = 3, .cols = 2});
    const V3 tip = move(base, face, 0.64 * r) + dir * (0.23 * r);
    draw.tube(base, tip, 0.035 * r, 0.026 * r, colour, 3);
    draw.bead(tip, face, 0.095 * r, 0.12 * r, core, 4, 2);
  }
}

void Towers::figwortFlower(const V3& base, const V3& face, double direction, double r, const Colour& colour) {
  const Frame around(face);
  for (int m = 0; m < 5; ++m)
    draw.blade(base, around(m * 2 * PI / 5), face, 0.58 * r, r * (water ? 0.31 : 0.22), 0.54 * r, 0.14 * r, leaf,
               {.fold = -0.27, .rows = 4, .cols = 2, .tip_colour = leaf * 1.62});
  const V3 lip = move(base, face, 0.97 * r);
  draw.bead(move(base, face, 0.54 * r), face, 0.51 * r, 0.57 * r, core, 10, 6);
  draw.bead(lip, face, 0.32 * r, 0.21 * r, colour * 0.22, 7, 4);
  for (int sign : {-1, 1}) {
    const V3 hood = radial(direction + sign * 0.43);
    draw.blade(lip, up, hood, 0.53 * r, 0.28 * r, 0.45 * r, 0.19 * r, colour,
               {.panel = 1, .shape = 0.41, .fold = -0.41, .rows = 5});
    const V3 pollen = move(lip, hood, 0.46 * r, -0.045 * r);
    draw.tube(lip, pollen, 0.046 * r, 0.031 * r, core, 3);
    draw.bead(pollen, up, 0.077 * r, 0.053 * r, Colour("#edc770"), 5, 2);
  }
  draw.blade(lip, up, radial(direction), r * 0.44, r * 0.23, -0.23 * r, -0.06 * r, colour,
             {.panel = 1, .rows = 4});
}

void Towers::loosestrifeFlower(const V3& base, const V3& face, double angle, double r, const Colour& colour) {
  const Frame around(face);
  for (int m = 0; m < 6; ++m) {
    const V3 petal = around(m * PI / 3);
    draw.blade(base, face, petal, r, 0.33 * r, 0.28 * r, -0.048 * r, colour,
               {.panel = 1, .shape = 0.48, .flare = 1.24, .ripple = 0.24, .rows = 5, .cols = 3, .phase = m + angle});
    const V3 anther = move(base, face, r * (m % 2 ? 0.63 : 0.41)) + petal * (r * 0.23);
    draw.tube(base, anther, 0.00044, 0.00031, tips, 3);
    draw.bead(anther, face, 0.056 * r, 0.084 * r, core, 4, 2);
  }
}

// Figwort cymes, sorrel sprays and loosestrife whorls shorten towards the tip.
// Keep the unopened flowers at the last nodes.
void Towers::tiers(const Stem& path) {
  const double a = path.angle;
  for (int j = 0; j < count; ++j) {
    const double t = (j + 0.26 * sin(a + 4 * j)) / count;
    const double r = max(size * (1 - 0.32 * t) * vary(), 1.88 * minimum);
    const V3 origin = path(1 - (loose ? 0.29 : 0.37) * (1 - t));
    const int arms = loose ? 4 + j % 2 : sorrel ? 1 : 2;
    for (int k = 0; k < arms; ++k) {
      const double angle = a + j * (figwort ? PI / 2 : turn) + k * 2 * PI / arms + 0.31 * (random() - 0.5);
      const V3 dir = radial(angle);
      const double reach = (loose ? 0.007 : sorrel ? 0.072 : 0.094) * (1 - 0.82 * t) * vary(1.03);
      const double rise = loose ? 0.014 * random() : 0.062 * vary(1.25);
      const V3 tip = move(origin, dir, reach, rise);
      stem(origin, tip, 0.002, 0.0012);
      if (!sorrel && k < 2) foliage(origin, angle, 0.41 - 0.32 * t, 0.73);
      const int flowers = loose ? 1 : sorrel ? 9 : 3;
      for (int i = 0; i < flowers; ++i) {
        const double u = double(i) / flowers;
        const double direction = angle + i * (figwort ? 2.05 : turn);
        const V3 side = radial(direction);
        const V3 joint = origin.lerp(tip, sorrel ? 1 - 0.86 * u : 1 - 0.54 * u);
        const V3 face = move(side, up, 0.21 + 0.84 * random()).normalized();
        const V3 base = move(joint, face, r * (figwort ? 2.14 : 0.85));
        const bool closed = buds || j == count - 1 || (i > 0 && t + 0.51 * u > 0.96);
        const Colour colour = tips * vary(0.8);
        if (loose) draw.tube(joint, base, 0.002, 0.003, stalk, 5);
        else draw.tube(joint, base, 0.0014, 0.0011, stalk, 4);
        if (sorrel) {
          const bool fruit = dry || (!closed && t - 0.28 * u < 0.48 + fade);
          if (closed && !dry) draw.bead(base, face, r * 0.52, r * 0.72, leaf, 6, 4);
          else sorrelFlower(base, face, side, r, fruit, colour);
        } else if (dry || closed) {
          const Colour bud = dry ? stalk : leaf.lerp(tips, loose ? 0.68 : 0.3);
          draw.bead(base, face, r * 0.43, r * 0.78, bud, 7, 4, "cone");
        } else if (figwort) {
          figwortFlower(base, face, direction, r, colour);
        } else {
          loosestrifeFlower(base, face, angle, r, colour);
        }
      }
    }
  }
}

// Tassels turn over a rounded shoulder before the weight of the glomerules draws them down.
// Shorter lateral ropes share that shoulder.
void Towers::tassel(const V3& base, double a, double scale) {
  const V3 dir = radial(a), side = radial(a + PI / 2);
  const double length = scale * (buds ? 0.114 : 0.362) * vary();
  const double arch = scale * 0.055 * vary(1.37);
  const double reach = scale * 0.087 * vary(0.95);
  const double radius = size * scale * (buds ? 0.58 : 1);
  const Colour colour = buds ? stalk : tips;
  V3 last = base;
  for (int j = 1; j <= 38; ++j) {
    const double t = j / 38.0;
    const double r = radius * (1 - 0.59 * pow(t, 4)) * vary(0.78);
    const double rise = arch * (1 - pow(1 - t, 14)) - length * pow(t, 1.63);
    const V3 point = move(base, dir, reach * (1 - pow(1 - t, 9)), rise) + side * (0.022 * t * sin(7 * t + a));
    draw.tube(last, point, 0.93 * r, 0.9 * r, buds ? leaf : core, 6);
    const V3 segment = point - last;
    const double depth = 0.68 * r + 0.51 * segment.length();
    const V3 axis = segment.normalized();
    const Frame around(axis);
    for (int k = 0; k < 5; ++k) {
      const V3 tuft = move(point, around(k * 2 * PI / 5 + j * turn), 0.74 * r);
      const V3 centre = tuft.lerp(last, 0.77 * random());
      const Colour shade = colour * vary(1.52);
      draw.bead(centre, axis, r * 0.64, depth, shade, 5, 3, "cone");
    }
    last = point;
  }
}

void Towers::branches(const Stem& path, double width) {
  const V3 top = path(1);
  const int number = tassels ? int(rounded(count * abundance)) : salad ? 1 : 2;
  for (int k = 0; k < number; ++k) {
    const double angle = path.angle + k * turn;
    const V3 side = radial(angle);
    const V3 base = path(0.23 + 0.55 * k / number);
    const double reach = p.spread * (tassels ? 0.46 : 0.29) * vary();
    const double rise = (top.y - base.y) * (0.54 + 0.38 * random());
    const V3 end = move(base, side, reach, rise);
    const V3 elbow = base.lerp(end, 0.46) + side * (reach * 0.22);
    stem(base, elbow, 0.71 * width, 0.48 * width);
    stem(elbow, end, 0.48 * width, 0.32 * width);
    foliage(elbow, angle + 1.1, tassels ? 0.97 : 0.49, 0.16);
    if (tassels) {
      foliage(elbow, angle - 1.1, 0.82, 0.24);
      foliage(base.lerp(elbow, 0.4), angle - 0.32, 1, 0.11);
      foliage(end, angle + PI, 0.77, 0.26);
      const double first = 0.74 * vary();
      tassel(end, angle, first);
      const double second = 0.47 * vary();
      tassel(end, angle + 1.31, second);
    } else {
      head(end, angle, 0.85);
    }
  }
}

void Towers::grow() {
  const double density = p.density * abundance;
  const int stems = density ? max(1, int(rounded(s.number("stems") * density))) : 0;
  const double phase = random() * PI * 2;
  const double width = tassels || water ? 0.0085 : burnet ? 0.0034 : 0.005;
  const auto girth = [width](double t) { return width * (1 - 0.66 * t); };
  const bool basal = sorrel || pink || burnet;
  const int rosette = sorrel ? 7 : 4;
  const int nodes = sorrel ? 0 : pink ? 3 : burnet ? 4 : loose || tassels ? 14 : 8;
  const int leaves = loose ? 3 : figwort ? 2 : 1;

  for (int i = 0; i < stems; ++i) {
    const double a = phase + turn * i + random() * 0.29;
    const double spread = p.spread * sqrt((i + 0.16) / stems);
    const double height = stature * (i ? 0.66 + 0.31 * random() : 1) * (buds ? 0.85 : 1);
    const double bend = (random() - 0.5) * 0.29 * p.spread;
    const Stem path{p, a, spread, height, bend, tassels};
    for (int j = 0; j < 12; ++j) {
      const double t = j / 12.0, u = (j + 1) / 12.0;
      const V3 base = path(t), end = path(u);
      stem(base, end, girth(t), girth(u), figwort || loose ? 4 : 7);
      if (water) {
        const Frame around((end - base).normalized());
        for (int k = 0; k < 4; ++k) {
          const V3 edge = around(k * PI / 2);
          draw.tube(move(base, edge, girth(t)), move(end, edge, girth(u)), 0.0023, 0.002, leaf, 3);
        }
      }
    }
    if (basal) {
      for (int j = 0; j < rosette; ++j) {
        const double scale = vary(0.67);
        foliage(path(0.024 + j * 0.009), a + turn * j, scale, 0.047 + 0.74 * j / rosette);
      }
    }
    for (int j = 0; j < nodes; ++j) {
      const double t = (j + 0.32 * sin(a + j * turn)) / nodes;
      const V3 base = path(0.094 + t * (figwort ? 0.54 : 0.69));
      for (int k = 0; k < leaves; ++k) {
        const double angle = a + (figwort ? PI / 2 : turn) * j + k * 2 * PI / leaves + 0.28 * sin(j);
        const double scale = (basal ? 0.76 : 1) * (1 - (tassels ? 0.18 : 0.56) * t) * vary(0.71);
        foliage(base, angle, scale, 0.08 + 0.29 * t);
      }
    }

    const V3 top = path(1);
    if (figwort || sorrel || loose) {
      draw.bead(top, up, 0.29 * size, 0.45 * size, dry ? stalk : leaf, 7, 4);
      tiers(path);
    } else if (burnet || bistort) {
      const double scale = i ? 0.9 * vary(0.72) : 1;
      head(top, a, scale);
    } else {
      for (int j = 0; j < 3; ++j) tassel(top, a + j * turn, 1 - 0.14 * j);
    }
    if (tassels || burnet) branches(path, width);
  }
}

}  // namespace

void drawUkTowers(const Recipe& p, const Row& s, Sink& sink, Random& random, bool is_picture) {
  // Only projected cards need a one-texel minimum for the supporting stems.
  const double minimum = is_picture ? 2.35 * s.number("spread") / (p.resolution - 8) : 0;
  Towers{p, s, Surfaces(sink, p), random, minimum}.grow();
}

}  // namespace treegen
