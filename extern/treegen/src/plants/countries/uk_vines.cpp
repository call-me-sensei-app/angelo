// Twining vines and tendril climbers trained around a support. Ported from plants/countries/uk-vines.js.
#include "plants/directions.hpp"
#include "plants/flowers.hpp"
#include "plants/surfaces.hpp"
#include "table.hpp"

namespace treegen {
namespace {

using std::cos, std::max, std::sin;

const Frame radial(up);
const Colour silk("#f3eddb"), pollen("#d7a341");

V3 offset(const V3& base, const V3& dir, double reach, double rise) {
  return base + dir * reach + up * rise;
}

struct Vine {
  const Recipe& p;
  const Row& s;
  Random& stem_random;
  Surfaces draw;
  double line;

  std::string_view form = s.text("form");
  bool vetch = form == "vetch", sweet = form == "sweetPea";
  bool pea = sweet || form == "everlasting", legume = pea || vetch;
  bool honey = form == "woodbine", kiwi = form == "kiwi", hop = form == "hop";
  bool spinach = form == "hablitzia", clematis = form == "clematis", bryony = form == "bryony";
  bool opposite = hop || honey || clematis;
  bool woody = honey || kiwi || clematis;

  // Seasonal organs must not advance the random stream of the permanent stems.
  Random seasonal{double(int64_t(p.seed) ^ 0x7519)};
  Random& random = woody ? seasonal : stem_random;
  bool buds = p.variant == "buds" || p.variant == "young";
  bool dry = p.variant == "dry";
  double fade = dry ? 0.87 : p.variant == "faded" ? 0.37 : p.variant == "ripe" ? 0.18 : 0;
  Colour leaf = Colour(p.leaf).lerp(Colour("#ac854b"), fade);
  Colour tips = Colour(p.tips).lerp(Colour("#efd4a0"), fade);
  Colour core = Colour(s.text("core")).lerp(Colour("#976333"), fade);
  Colour stalk = leaf.lerp(Colour(kiwi ? "#bc4244" : "#c3db83"), kiwi ? 0.82 : 0.26);
  Colour bark = woody ? Colour("#755036") : stalk;
  Colour twig = stalk.lerp(bark, woody ? 0.64 : 0);
  double blade_length = s.number("bladeLength"), blade_width = s.number("bladeWidth");
  int flowers = int(s.number("count"));

  double vary(Random& sample, double amount = 0.56) { return 1 + (sample() - 0.5) * amount * p.variation; }
  void branch(const V3& base, const V3& end, double width) {
    draw.tube(base, end, max(width, line), max(0.72 * width, line), twig, 5);
  }
  void broadLeaf(const V3& base, const V3& dir, double length, double width, double drop, const Colour& colour);
  void tendril(const V3& base, double angle, double length);
  void foliage(const V3& base, double angle, double scale);
  void peaFlower(const V3& base, const V3& dir, double r);
  void trumpet(const V3& base, const V3& dir, double r, bool closed);
  void star(const V3& base, const V3& dir, double r);
  void cone(const V3& base, double r);
  void fruit(const V3& base, const V3& dir, double r);
  void spray(const V3& joint, const V3& dir, double t, double r, bool mature);
  void cluster(const V3& base, double angle, bool mature);
  void grow();
};

// A continuous sheet radiates from the petiole. The back lobes fold behind the attachment to form a heart.
void Vine::broadLeaf(const V3& base, const V3& dir, double length, double width, double drop, const Colour& colour) {
  const V3 side = dir.cross(up);
  const bool lobed = hop || bryony;
  const int steps = lobed ? 40 : 28;
  const double roll = 1.3 * (random() - 0.5);
  Sink& sink = draw.sink();
  for (int j = 0; j <= 3; j++) {
    const double t = (j + 0.01) / 3.01;
    for (int i = 0; i <= steps; i++) {
      const double a = (2.0 * i / steps - 1) * PI;
      const double vein = cos(5 * a);
      const double cut = lobed ? 1 - (hop ? 0.44 : 0.34) * square((1 - vein) / 2) : 1;
      const double edge = hop && i % 2 ? 0.9 : 1;
      const double r = t * cut * edge;
      const double x = sin(a) * r;
      const double y = (0.5 + 0.5 * cos(a) - 0.51 * std::pow(sin(a / 2), 4) * square(sin(a * 2))
                        - (spinach ? 0.16 * square(sin(a)) : 0)) * r;
      V3 pos = offset(base, dir, length * y, length * (drop * y + 0.12 * sin(PI * t))) + side * (x * width);
      pos.y += width * (roll * x + 0.15 * x * x + 0.06 * r * vein);
      const Colour shade = colour * (0.88 + 0.26 * y + 0.12 * vein);
      sink.vertex(pos * p.height, up, 0.625 + 0.104 * x, 0.57 + 0.15 * y, shade);
      if (i && j) draw.stitch(sink.count - 1, uint32_t(steps));
    }
  }
}

void Vine::tendril(const V3& base, double angle, double length) {
  const V3 dir = radial(angle), side = radial(angle + PI / 2);
  const int coils = bryony ? 3 : 2;
  V3 last = base;
  for (int j = 1; j <= 6 * coils; j++) {
    const double t = double(j) / (6 * coils), a = j * PI / 3;
    const V3 point = offset(base, dir, length * (0.35 + 0.65 * t), 0.12 * length * (1 - cos(a)))
                     + side * (0.12 * length * sin(a));
    draw.tube(last, point, 0.0006, 0.0005, stalk, 3);
    last = point;
  }
}

void Vine::foliage(const V3& base, double angle, double scale) {
  const double length = blade_length * scale, width = blade_width * scale;
  const Colour colour = leaf * vary(random, 1.18);
  const V3 dir = radial(angle);
  const double rise = random() * 0.79 - 0.55 - fade * 0.32;
  const V3 end = offset(base, dir, length * (legume || clematis ? 1 : honey ? 0.12 : 0.44), length * 0.19);
  draw.tube(base, end, max(0.00078, 0.64 * line), max(0.00048, 0.55 * line), stalk, 4);
  if (hop || spinach || bryony) broadLeaf(end, dir, length, width, rise - 0.36, colour);
  if (bryony && random() > 0.5) tendril(base, angle + PI, 1.24 * length);
  if (legume || clematis) {
    const int pairs = vetch ? 8 : pea ? 1 : 2;
    for (int j = 0; j < pairs; j++) {
      const double t = pea ? 0.39 : 0.17 + 0.78 * j / pairs;
      const V3 joint = base.lerp(end, t);
      const double size = length * (vetch ? 0.27 : pea ? 1 : 0.49) * (1.13 - 0.33 * t);
      for (int sign : {-1, 1}) {
        const double torsion = 1.52 * (random() - 0.5);
        draw.blade(joint, up, radial(angle + sign * (pea ? 0.85 : 1.43 - 0.71 * t)), size, width,
                   (rise - 0.22 + sign * 0.13) * size, 0.18 * size, colour,
                   {.serration = clematis ? 0.14 : 0,
                    .shape = sweet ? 0.46 : 0.74,
                    .rows = vetch ? 4 : 8,
                    .cols = pea ? 4 : 2,
                    .torsion = torsion});
      }
    }
    if (legume) {
      tendril(end, angle, length * 0.55);
      tendril(end, angle + 1.26, length * 0.36);
    }
  }
  if (woody) {
    const double size = length * (clematis ? 0.54 : 1);
    const double torsion = 1.52 * (random() - 0.5);
    draw.blade(end, up, dir, size, width, size * (rise - 0.36), 0.19 * size, colour,
               {.serration = kiwi ? 0.085 : clematis ? 0.12 : 0,
                .shape = honey ? 0.51 : 0.67,
                .flare = honey ? 0.14 : -0.59,
                .rows = kiwi ? 16 : 8,
                .cols = clematis ? 2 : 4,
                .torsion = torsion});
  }
}

// A reflexed standard above two cupped wings and a narrow projecting keel.
void Vine::peaFlower(const V3& base, const V3& dir, double r) {
  const V3 throat = offset(base, dir, r * 0.37, vetch ? -0.44 * r : 0);
  draw.tube(base, throat, 0.13 * r, 0.24 * r, core, 5);
  const BladeStyle petal{.panel = 1, .shape = 0.48, .flare = 0.83, .rows = vetch ? 5 : 9, .cols = vetch ? 3 : 6};
  BladeStyle standard = petal;
  standard.tip_colour = tips;
  standard.notch = 0.13;
  standard.ripple = sweet ? 0.16 : 0.06;
  standard.fold = 0.32;
  draw.blade(throat, dir, up, r * (vetch ? 0.5 : 1.14), r * (vetch ? 0.44 : 0.84),
             r * (vetch ? 0.71 : -0.26), 0.31 * r, core, standard);
  BladeStyle wing = petal;
  wing.fold = -0.49;
  wing.ripple = sweet ? 0.1 : 0.03;
  const V3 forward = (dir + up * (vetch ? -0.78 : -0.27)).normalized();
  for (int sign : {-1, 1})
    draw.blade(throat, dir.cross(up) * sign, forward, r, r * 0.42, 0.17 * r, 0.18 * r, tips, wing);
  BladeStyle keel = petal;
  keel.fold = 0.8;
  draw.blade(throat, up, dir, 0.94 * r, 0.18 * r, -0.4 * r, -0.19 * r, core, keel);
}

void Vine::trumpet(const V3& base, const V3& dir, double r, bool closed) {
  const V3 axis = (dir + up * (closed ? 2.65 : 0.37)).normalized();
  const V3 throat = base + axis * (0.69 * r);
  draw.tube(base, throat, 0.043 * r, 0.083 * r, closed ? core : tips, 7);
  if (closed) return draw.bead(throat, axis, 0.09 * r, 0.21 * r, core, 8, 5);
  const V3 normal = (up - axis * (up.dot(axis) / axis.lengthSq())).normalized();
  for (int j = -2; j <= 2; j++) {
    const bool lower = j == 2;
    const V3 side = normal.turned(axis, lower ? PI : (j + 0.5) * 0.45);
    draw.blade(throat, side, axis, 0.31 * r, (lower ? 0.087 : 0.083) * r, 0.35 * r, -0.08 * r, tips,
               {.panel = 1, .flare = -0.16, .rows = 7, .cols = 3});
    const V3 anther = throat + axis * (0.58 * r) + side * (r * 0.14);
    draw.tube(throat, anther, 0.009 * r, 0.006 * r, tips, 3);
    draw.bead(anther, axis, 0.02 * r, 0.043 * r, pollen, 4, 2);
  }
}

void Vine::star(const V3& base, const V3& dir, double r) {
  const V3 axis = (dir + up * (kiwi ? -0.85 : 0.34)).normalized();
  const Frame around(axis);
  if (clematis) {
    // Four reflexed sepals almost hidden by a burst of long, fine stamens.
    for (int j = 0; j < 4; j++)
      draw.blade(base, axis, around(PI * j / 2), 0.8 * r, 0.19 * r, -0.34 * r, 0.16 * r, tips,
                 {.panel = 1, .shape = 0.5, .flare = 0.3, .rows = 4, .cols = 2});
    for (int j = 0; j < 22; j++) {
      const double spread = 0.25 + 0.8 * std::sqrt((j + 0.5) / 22);
      const V3 stamen = (axis + around(turn * j) * (spread * 1.3)).normalized();
      const double reach = r * (1 - 0.12 * spread) * vary(random, 0.3);
      draw.blade(base, around(turn * j + PI / 2), stamen, reach, 0.055 * r, 0, 0.05 * r, tips,
                 {.panel = 1, .shape = 0.7, .rows = 2, .cols = 1, .tip_colour = j % 3 ? tips : core});
    }
    return draw.bead(base, axis, 0.13 * r, 0.3 * r, core, 5, 3);
  }
  for (int j = 0; j < 5; j++)
    draw.blade(base, axis, around(2 * PI * j / 5), r, r * (kiwi ? 0.49 : 0.39), (kiwi ? 0.33 : 0.18) * r, -0.12 * r,
               bryony ? stalk.lerp(tips, 0.55) : tips,
               {.panel = 1, .shape = bryony ? 0.85 : 0.46, .flare = bryony ? -0.58 : 0.52, .ripple = 0.065,
                .rows = bryony ? 4 : 6, .cols = bryony ? 2 : 4, .tip_colour = tips});
  draw.bead(base, axis, 0.26 * r, 0.28 * r, kiwi ? leaf : core);
  if (bryony) return;
  for (int j = 0; j < 16; j++) {
    const V3 tip = base + axis * (r * (0.64 - 0.015 * j)) + around(turn * j) * (0.03 * r * j);
    draw.tube(base, tip, 0.031 * r, 0.018 * r, tips, 3);
    draw.bead(tip, axis, 0.048 * r, 0.084 * r, core, 4, 2);
  }
}

void Vine::cone(const V3& base, double r) {
  const V3 axis = -up;
  draw.bead(base + axis * r, axis, 0.45 * r, r, core, 7, 5, "cone");
  for (int j = 0; j < 17; j++) {
    const double t = j / 17.0;
    const V3 dir = radial(j * turn);
    const double scale = r * (1 - 0.54 * t * t);
    const V3 bract = base + axis * (1.62 * r * t);
    draw.blade(bract, axis, dir, 0.52 * scale, 0.38 * scale, 0.93 * scale, -0.24 * scale, core,
               {.shape = 0.54, .fold = -0.39, .flare = 0.58, .rows = 5, .cols = 3, .tip_colour = tips});
    if (!fade) draw.tube(bract, offset(bract, dir, scale * 0.67, -0.7 * scale), r * 0.018, r * 0.007, tips, 3);
  }
}

void Vine::fruit(const V3& base, const V3& dir, double r) {
  if (clematis) {
    // Each achene trails one long, curling, feathery style.
    draw.bead(base, up, 0.2 * r, 0.2 * r, core, 5, 3);
    for (int j = 0; j < 26; j++) {
      const double y = 1 - 1.85 * (j + 0.5) / 26;
      const V3 out = radial(j * turn) * std::sqrt(1 - y * y) + up * y;
      const double reach = 1.75 * r * vary(random, 0.4);
      const double rise = (random() - 0.5) * 1.9 * r;
      const double torsion = 2 * random();
      draw.blade(base + out * (0.12 * r), radial(j * turn + PI / 2), out, reach, 0.075 * r, rise, 0.5 * r, silk,
                 {.panel = 1, .shape = 0.6, .rows = 6, .cols = 1, .torsion = torsion});
    }
  } else if (legume) {
    const V3 axis = (dir - up * 1.38).normalized();
    draw.blade(base, up, axis, 3.14 * r, 0.24 * r, 0.35 * r, -0.24 * r, leaf,
               {.shape = 0.48, .fold = 0.46, .ripple = 0.06, .rows = 7});
  } else {
    const double size = r * (honey ? 0.14 : kiwi ? 0.69 : 0.54);
    const double length = kiwi ? size * 1.45 : size;
    const V3 axis = (dir - up * 3).normalized();
    const Colour colour = kiwi ? leaf : Colour("#de3221").lerp(Colour("#842e21"), fade);
    draw.bead(base + axis * length, axis, size, length, colour, 9, 6);
  }
}

// Fine sprays along a Caucasian spinach panicle.
void Vine::spray(const V3& joint, const V3& dir, double t, double r, bool mature) {
  const double reach = 0.034 * (1 - 0.8 * t) * vary(random);
  const double rise = 0.02 * vary(random);
  const V3 end = offset(joint, dir, reach, rise);
  draw.tube(joint, end, 0.00042, 0.00022, stalk, 3);
  for (int k = 0; k < 11; k++) {
    const V3 point = joint.lerp(end, k / 10.0);
    const V3 tip = offset(point, radial(k * turn), 0.003, 0.003);
    draw.tube(point, tip, 0.00023, 0.00015, stalk, 3);
    const Colour shade = buds ? leaf : mature || k % 3 == 0 ? core : tips;
    draw.bead(tip, up, r * (buds ? 0.56 : 1), r, shade, 5, 3);
    if (!buds && !mature && k % 3 == 1)
      for (int i = 0; i < 5; i++)
        draw.blade(tip, up, radial(i * 2 * PI / 5), 1.45 * r, 0.5 * r, 0.64 * r, -0.16 * r, tips,
                   {.panel = 1, .rows = 2, .cols = 2});
  }
}

void Vine::cluster(const V3& base, double angle, bool mature) {
  const double r = s.number("size") * vary(random);
  const double reach = vetch ? 0.041 : pea ? 0.051 : spinach ? 0.071 : 0;
  const V3 end = offset(base, radial(angle), 0.26 * reach, reach);
  if (reach) draw.tube(base, end, max(0.00078, 0.64 * line), max(0.00048, 0.55 * line), stalk, 4);
  for (int j = 0; j < flowers; j++) {
    const double t = double(j) / (flowers - 1);
    const V3 dir = radial(angle + (vetch ? 0.64 * sin(j * 2.74) : j * turn));
    const V3 joint = base.lerp(end, t);
    if (spinach) {
      spray(joint, dir, t, r, mature);
      continue;
    }
    const double pedicel = honey    ? 0.0028
                         : legume   ? r * (vetch ? 0.72 : 1.1) * vary(random)
                         : clematis ? 0.006 + 0.024 * random()
                                    : 0.009 + 0.01 * random();
    const double rise = kiwi || hop ? -0.012 * vary(random, 1.8) : legume ? 0.19 * r : (clematis ? 0.026 : 0.014) * t;
    const V3 point = offset(joint, dir, pedicel, rise);
    const double size = r * (0.89 + 0.15 * cos(j * turn) - (vetch ? 0.14 * t : 0));
    draw.tube(joint, point, 0.00047, 0.00031, stalk, 4);
    const bool closed = buds || (legume && t >= 0.8) || (honey && j > 6) || (clematis && j % 5 == 4);
    // Seed heads are twice as wide as the flowers, so fewer fill the spray.
    if (clematis && mature && j > 5) continue;
    if (hop && !buds) cone(point, size);
    else if (mature) fruit(point, dir, size);
    else if (honey) trumpet(point, dir, r, closed);
    else if (closed) draw.bead(point, up, 0.35 * r, 0.57 * r, stalk, 6, 3);
    else if (legume) peaFlower(point, dir, size);
    else star(point, dir, size);
  }
}

void Vine::grow() {
  const double density = p.density * (p.variant == "sparse" ? 0.5 : p.variant == "peak" ? 1.4 : 1);
  const int count = density ? max(1, int(rounded(s.number("stems") * density))) : 0;
  const double phase = stem_random() * 2 * PI;
  const double drift = p.variant == "windswept" ? 0.22 * p.spread : 0;
  const int nodes = legume ? 18 : woody ? 26 : 23;
  const double girth = woody ? 0.0038 : hop ? 0.0023 : 0.0015;
  for (int i = 0; i < count; i++) {
    const double angle = phase + i * turn + 0.4 * stem_random();
    const double height = s.number("stature") * (i ? 0.64 + 0.35 * stem_random() : 1);
    const double spread = (p.spread - drift) * (0.23 + 0.32 * stem_random());
    const double twist = (hop ? 29 : honey ? 22 : kiwi ? 16 : 11) * vary(stem_random);
    const double sweep = (stem_random() - 0.5) * (hop ? 0.56 : 1.7);
    const auto stem = [&](double t) {
      const double arch = (pea ? 0.38 : hop ? 0.065 : 0.16) * sin(PI * t);
      V3 point = offset({}, radial(angle + sweep * t), spread * (0.08 + 0.78 * t + arch), height * t);
      point += radial(angle + twist * t) * (p.spread * (0.05 + 0.075 * sin(PI * t)));
      point.x += p.lean * point.y + drift * t * t;
      return point;
    };
    V3 last = stem(0);
    for (int j = 1; j <= nodes; j++) {
      const double t = j == nodes ? 1 : (j + 0.42 * (stem_random() - 0.5)) / nodes;
      const V3 node = stem(t);
      const double radius = max(line, girth * (1 - 0.78 * t));
      draw.tube(last, node, max(line, girth * (1 - 0.78 * (j - 1) / nodes)), radius, bark.lerp(stalk, t * t), 6);
      const double a = angle + j * (opposite ? PI / 2 : turn) + 0.61 * stem_random();
      if (pea) {
        const V3 axis = node - last;
        for (int sign : {-1, 1})
          draw.blade(last, radial(a), axis.normalized(), axis.length(), 0.002, 0.0013 * sign, 0.0006 * sign,
                     leaf, {.shape = 0.2, .rows = 3, .cols = 2});
      }
      last = node;
      if (woody && t < 0.16) continue;
      const double scale = (1 - 0.31 * std::pow(t, 5)) * vary(random);
      foliage(node, a, scale);
      if (opposite) foliage(node, a + PI, scale);
      const bool spent = dry || p.variant == "ripe" || (p.variant == "faded" && t < 0.8) ||
                         // Lower sprays set seed while the tips still flower.
                         (!buds && ((clematis && t < 0.4) || (kiwi && t < 0.6)));
      if (t < 0.3 || (j != nodes && j % (woody ? 4 : 3))) {
        // Panicles also stand out from the axils between the side shoots.
        if (t > 0.3 && (bryony || clematis) && j % 2) {
          const V3 axil = offset(node, radial(a + 0.4), p.spread * (bryony ? 0.16 : 0.3) * vary(random), 0.02);
          branch(node, axil, 0.0007);
          cluster(axil, a + 0.4, spent);
        }
        continue;
      }
      const double direction = j == nodes ? angle + sweep : a;
      V3 base = node;
      if (j != nodes) {
        const double length = p.spread * (legume ? 0.23 : 0.34) * vary(stem_random);
        const double rise = 0.034 * vary(stem_random, 1.6);
        const V3 elbow = offset(node, radial(direction), 0.52 * length, rise);
        const double lift = woody || hop ? 0.04 * (stem_random() - 0.58) : 0.027;
        base = offset(elbow, radial(direction + 0.53), 0.48 * length, lift);
        branch(node, elbow, 0.0011);
        branch(elbow, base, 0.0007);
        foliage(elbow, direction - 1.34, 0.84);
        if (opposite) foliage(elbow, direction + 1.8, 0.84);
        if (woody) {
          foliage(base, direction - 1.47, 0.71);
          if (opposite) foliage(base, direction + 1.62, 0.71);
        }
      }
      cluster(base, direction, spent);
    }
  }
}

}  // namespace

void drawUkVines(const Recipe& p, const Row& s, Sink& sink, Random& random, bool is_picture) {
  // Thicken the winding scaffold to one texel on projected cards, including close-up views.
  const double line = is_picture ? 2.55 * s.number("spread") / p.resolution : 0;
  Vine{p, s, random, Surfaces(sink, p), line}.grow();
}

}  // namespace treegen
