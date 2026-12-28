// Flowers of Bohemian glades and banks, from plants/countries/cz-glades.js.
#include "plants/directions.hpp"
#include "plants/flowers.hpp"
#include "plants/surfaces.hpp"
#include "table.hpp"

namespace treegen {
namespace {

using std::abs, std::cos, std::max, std::min, std::pow, std::sin, std::sqrt;

// The glade plants measure angles in the frame of the upright stem.
const Frame radial(up);

struct Sample {
  V3 point;
  Colour shade;
};

struct Glade {
  const Recipe& p;
  const Row& s;
  Random& random;
  Surfaces draw;
  const double line;  // minimum stalk radius for a projected picture

  const bool cluster = s.is("form", "carthusian");
  const bool pink = cluster || s.is("form", "maiden");
  const bool cinquefoil = s.is("form", "cinquefoil");
  const bool buttercup = s.is("form", "repens");
  const bool runner = cinquefoil || buttercup;
  const bool columbine = s.is("form", "columbine");
  const bool pasque = s.is("form", "pratensis");
  const bool spurge = s.is("form", "cyparissias");
  const bool buds = p.variant == "buds" || p.variant == "young";
  const bool dry = p.variant == "dry" || p.variant == "ripe";
  const bool faded = p.variant == "faded";
  const Colour straw{"#c6a46c"}, silk{"#eee6d7"};
  const double fade = dry ? 0.94 : faded ? 0.39 : 0;
  const Colour leaf = Colour(p.leaf).lerp(straw, fade);
  const Colour stem = leaf.lerp(Colour("#bcb876"), 0.32);
  const Colour tips = Colour(p.tips).lerp(spurge && faded ? Colour("#df7054") : straw, fade);
  const Colour core = Colour(s.text("core")).lerp(straw, fade);
  const double radius = max(s.number("size"), line * 1.88);
  const double blade_length = s.number("bladeLength"), blade_width = s.number("bladeWidth");
  const int petals = int(s.number("count"));

  double vary(double amount = 0.52) { return 1 + (random() - 0.5) * amount * p.variation; }

  void stalk(const V3& from, const V3& to, double r, double end) {
    draw.tube(from, to, max(line, r), max(line, end), stem, 5);
  }
  void stalk(const V3& from, const V3& to, double r) { stalk(from, to, r, 0.76 * r); }

  // Custom sheets have their own atlas inset. Stitch only to the previous row
  // so the same indices work with the rolling buffer of ProjectedAtlas.
  template <class Surface>
  void sheet(int rows, int cols, int panel, Surface sample) {
    Sink& sink = draw.sink();
    for (int j = 0; j <= rows; j++) {
      const double t = double(j) / rows;
      for (int i = 0; i <= cols; i++) {
        const double u = double(i) / cols;
        const auto [point, shade] = sample(2 * u - 1, t, i, j);
        sink.vertex(point * p.height, up, 0.514 + 0.25 * panel + 0.222 * u, 0.514 + 0.222 * t, shade);
        if (i && j) draw.stitch(sink.count - 1, uint32_t(cols));
      }
    }
  }

  void fan(const V3& base, double angle, double scale, double rise, int lobes, double arc, double cut,
           const Colour& colour);
  void foliage(const V3& base, double angle, double scale, double rise);
  void anthers(const V3& base, const V3& axis, const Frame& around, double r, int n, double lift, double spread);
  void bloom(const V3& base, double angle, double rise, bool closed = false);
  void spur(const V3& base, const V3& axis, const V3& dir, const V3& side, double r, const Colour& colour);
  void bell(const V3& base, double angle, bool closed);
  void ruff(const V3& base, double angle, double length, double width, double rise);
  void nodding(const V3& top, double angle, bool closed = false);
  void spurgeHead(const V3& top, double angle);
  void spray(const V3& top, double angle);
  void basalLeaves(const V3& root, double a);
  void spurgeLeaves(const V3& previous, const V3& joint, int j, double t, double a, double angle);
  void grow();
};

// A scalloped fan for kidney leaves, ternate leaflets and palmate blades.
void Glade::fan(const V3& base, double angle, double scale, double rise, int lobes, double arc, double cut,
                const Colour& colour) {
  const V3 dir = radial(angle), side = radial(angle + PI / 2);
  const double tilt = 0.45 * sin(7 * angle);
  const int steps = runner ? 8 : 6;
  sheet(scale > 0.65 ? 4 : 3, lobes * steps, 0, [&](double x, double t, int i, int) {
    const double a = x * arc;
    const double wave = cos(x * PI * lobes);
    const double sinus = square((1 - wave) * 0.5);
    const double tooth = runner ? 0.085 * (i % 2) + 0.15 * (i % (steps / 2) == steps / 4.0) : 0;
    const double reach = scale * (0.012 + t) * (1 - cut * sinus - tooth) * (1 - 0.26 * pow(x, 6));
    const double y = blade_length * reach * (cos(a) + 0.17 * square(sin(a)));
    const double z = blade_width * reach * sin(a);
    V3 point = base + dir * y + up * (rise * y + z * tilt) + side * z;
    point.y += blade_length * scale * (0.17 * sin(PI * t) + 0.067 * t * wave);
    const double light = 0.74 + 0.29 * t + 0.13 * wave + (i % steps == steps / 2 ? 0.24 : 0);
    return Sample{point, colour * light};
  });
}

void Glade::foliage(const V3& base, double angle, double scale, double rise) {
  const double length = scale * blade_length;
  Colour colour = leaf * vary(1.19);
  const double petiole = length * (columbine ? 1.65 : 0.86);
  const V3 joint = base + radial(angle) * petiole + up * (petiole * rise);
  stalk(base, joint, 0.0027 * scale);
  if (cinquefoil) {
    for (int j = -2; j <= 2; j++) {
      const double size = scale * (1 - 0.062 * j * j);
      draw.blade(joint, up, radial(angle + j * 1.03), size * blade_length, size * blade_width,
                 length * (0.06 + 0.12 * j), length * 0.14, colour,
                 {.serration = 0.24, .shape = 0.53, .flare = 0.74, .rows = 14, .cols = 2, .torsion = j * 0.34});
    }
    return;
  }
  // Buttercup has a long-stalked middle leaflet. Columbine branches
  // again, giving the lower leaves three groups of three leaflets.
  for (int k = -1; k <= 1; k++) {
    const double a = angle + k * 1.32;
    const double reach = length * (columbine ? 1.13 : k ? 0.156 : 0.47);
    const V3 fork = joint + radial(a) * reach + up * (reach * (0.11 + 0.13 * k));
    stalk(joint, fork, scale * 0.0019);
    if (columbine) {
      for (int j = -1; j <= 1; j++) {
        const double b = a + j * 1.17;
        const V3 end = fork + radial(b) * (length * 0.25);
        stalk(fork, end, scale * 0.0013);
        fan(end, b, scale * 0.69, 0.15 * j, 3, 2.03, 0.35, colour);
      }
    } else {
      fan(fork, a, scale * (k ? 0.83 : 1), 0.24 * k, 3, 1.59, 0.43, colour);
    }
  }
}

void Glade::anthers(const V3& base, const V3& axis, const Frame& around, double r, int n, double lift, double spread) {
  for (int k = 0; k < n; k++) {
    const V3 end = base + axis * (r * (lift + 0.055 * (k % 3)))
                   + around(k * turn) * (spread * r * (1 - 0.26 * (k % 2)));
    draw.tube(base, end, r * 0.018, r * 0.012, runner ? tips : silk, 3);
    draw.bead(end, axis, 0.032 * r, 0.065 * r, core, 5, 3);
  }
}

// Clawed, serrate limbs on the pinks, and rounded, cupped or heart-shaped petals on the yellow runners.
void Glade::bloom(const V3& base, double angle, double rise, bool closed) {
  const V3 axis = (radial(angle) + up * rise).normalized();
  const Frame around(axis);
  const double r = radius * vary(0.34);
  const Colour colour = tips * vary(0.45);
  const V3 mouth = pink ? base + axis * (r * 1.21) : base;
  if (pink) {
    const Colour husk = cluster ? Colour("#703942").lerp(straw, fade) : stem;
    draw.tube(base, mouth, 0.186 * r, 0.139 * r, husk, 8);
    for (int j = 0; j < 5; j++)
      draw.blade(base, axis, around(j * 2 * PI / 5), 0.3 * r, 0.159 * r, r * (cluster ? 1.15 : 0.68), -0.13 * r,
                 husk, {.rows = 5, .cols = 2, .tip_colour = cluster ? straw * 0.52 : leaf});
  } else {
    const int sepals = cinquefoil ? 10 : 5;
    const V3 cup = base + axis * (-0.23 * r);
    draw.bead(cup, axis, 0.19 * r, 0.26 * r, stem, 6, 3);
    for (int j = 0; j < sepals; j++)
      draw.blade(cup, axis, around(j * 2 * PI / sepals + PI / 5), r * (closed || buds ? 0.23 : 0.62), 0.16 * r,
                 r * (closed || buds ? 0.91 : 0.24), -0.084 * r, leaf, {.flare = -0.55, .rows = 4, .cols = 2});
  }
  if (closed || buds || dry) {
    draw.bead(mouth + axis * (0.27 * r), axis, 0.236 * r, 0.41 * r, dry ? straw : colour, 7, 4, "ribbed");
    return;
  }
  const double lift = buttercup ? 0.48 : 0.17;
  const double width = pink ? 0.474 : 0.523;
  for (int j = 0; j < petals; j++) {
    const double a = j * 2 * PI / petals + 0.025 * cos(angle + j * turn);
    const V3 dir = around(a), side = around(a + PI / 2);
    const double size = 1 + 0.05 * sin(3 * a + angle);
    sheet(pink ? 8 : 6, pink ? 14 : 10, 1, [&](double x, double t, int i, int row) {
      const double edge = pink ? 0.216 * x * x + (i % 2) * (0.105 + 0.03 * cos(7 * x)) : 0.353 * x * x;
      const double notch = cinquefoil ? 0.224 * square(1 - abs(x)) : 0;
      const double reach = t * (size - (edge + notch) * pow(t, 3));
      const double span = width * x * (0.025 + t * (1.32 - 0.47 * pow(t, 3)));
      V3 point = mouth + dir * (r * reach) + side * (r * span);
      point += axis * (r * t * (lift + 0.13 * x * x + 0.033 * cos(a + 9 * x) + 0.083 * sin(PI * t + a)
                                + 0.056 * x - (faded ? 0.57 * t : 0)));
      Colour shade = colour * (0.61 + 0.47 * t + 0.115 * cos(16 * x) - 0.16 * square(x));
      if (pink) {
        shade = shade.lerp(silk, 0.62 * pow(1 - t, 4));
        if (!cluster && row == 3) shade = shade.lerp(core, 0.96);
        if (!cluster && row == 4 + (i + j) % 2 && i % 3 == 1) shade = shade.lerp(silk, 0.86);
      } else {
        shade = shade.lerp(core, 0.85 * square(1 - t));
        if (!cinquefoil && row == 4) shade = shade.lerp(silk, 0.23 * (1 - x * x));
      }
      return Sample{point, shade};
    });
  }
  draw.bead(mouth, axis, 0.147 * r, 0.243 * r, runner ? stem : silk, 9, 5, "ribbed");
  anthers(mouth, axis, around, r, runner ? 18 : 10, runner ? 0.22 : 0.33, runner ? 0.32 : 0.234);
}

// A hollow, tapering spur continues each inner petal. The tip bends
// through half a circle behind the outer whorl of five sepals.
void Glade::spur(const V3& base, const V3& axis, const V3& dir, const V3& side, double r, const Colour& colour) {
  sheet(12, 8, 1, [&](double x, double t, int, int) {
    const double bend = PI * max(0.0, (t - 0.68) / 0.32);
    const double reach = 1.13 - 3.04 * min(t, 0.68) - 0.18 * sin(bend);
    const double width = 0.031 + 0.286 * pow(1 - t, 1.28);
    const double a = x * PI;
    const double centre = 0.305 + 0.094 * (1 - t) + 0.167 * (1 - cos(bend));
    const V3 point = base + axis * (r * (reach + width * cos(a) * sin(bend)))
                     + dir * (r * (centre + width * cos(a) * cos(bend))) + side * (r * width * sin(a));
    const Colour shade = colour * (0.72 + 0.18 * cos(4 * a) + 0.26 * t);
    return Sample{point, shade.lerp(silk, 0.57 * pow(1 - t, 9))};
  });
}

void Glade::bell(const V3& base, double angle, bool closed) {
  const V3 axis = (radial(angle) + up * (-1.07 * vary(1.5))).normalized();
  const Frame around(axis);
  const double r = radius * vary(0.31);
  const Colour colour = tips * vary(0.62);
  if (dry || buds || closed) {
    const V3 direction = dry ? up : axis;
    const V3 head = base + direction * (0.61 * r);
    draw.bead(head, direction, r * 0.4, r * 0.68, dry ? straw : colour, 10, 6, "ribbed");
    if (dry && pasque) {
      for (int j = 0; j < 38; j++)
        draw.blade(head, up, radial(j * turn), r * 1.03 * sin(j * 0.041), 0.034 * r, r * (1.75 - j * 0.036),
                   0.37 * r, silk, {.rows = 5, .cols = 1, .torsion = double(j)});
    }
    return;
  }
  for (int j = 0; j < petals; j++) {
    const double a = 2 * PI * j / petals;
    const V3 dir = around(a), side = around(a + PI / 2);
    if (columbine) {
      spur(base, axis, dir, side, r, colour);
      draw.blade(base, axis, around(a + PI / 5), 1.12 * r, 0.42 * r, r * (0.75 + 0.21 * sin(a)), -0.27 * r,
                 colour * 1.19, {.panel = 1, .shape = 0.84, .ripple = 0.051, .rows = 9, .torsion = 0.3 * sin(a)});
    } else {
      // The six overlapping tepals turn out only at the ends.
      sheet(9, 6, 1, [&](double x, double t, int i, int) {
        const double width = 0.425 * x * (0.05 + pow(sin(PI * t), 0.57));
        const double reach = 0.088 + 0.48 * sin(t * 2.12) + 0.39 * pow(t, 8) - 0.14 * x * x * sin(PI * t);
        const V3 point = base + axis * (r * (1.57 * t - 0.24 * pow(t, 9)))
                         + dir * (r * (reach + 0.038 * (j % 2))) + side * (r * width);
        const Colour shade = colour * (0.62 + 0.52 * t + 0.19 * cos(8 * x));
        return Sample{point, shade.lerp(silk, (i % 3 ? 0.019 : 0.19) * (1 - t))};
      });
      for (int k = 1; k <= 16; k++) {
        const double t = k / 21.0;
        const V3 out = around(a + 0.36 * sin(turn * k));
        const V3 start = base + axis * (r * 1.57 * t) + out * (r * (0.086 + 0.48 * sin(t * 2.12)));
        draw.blade(start, out, axis, 0.149 * r, 0.008 * r, 0.079 * r, 0.03 * r, silk, {.rows = 2, .cols = 1});
      }
    }
  }
  const V3 centre = base + axis * (r * (pasque ? 0.51 : 0.81));
  draw.tube(base, centre, 0.11 * r, 0.14 * r, stem);
  anthers(centre, axis, around, r, 23, 0.46, 0.31);
}

void Glade::ruff(const V3& base, double angle, double length, double width, double rise) {
  const V3 end = base + radial(angle) * length + up * rise;
  stalk(base, end, 0.0034);
  for (int j = 0; j < 5; j++) {
    const V3 start = base.lerp(end, 0.23 + 0.14 * j);
    for (int sign : {-1, 1}) {
      const V3 side = radial(angle + sign * (0.79 - 0.076 * j));
      const double reach = width * (1.26 - 0.14 * j);
      for (int k = -1; k <= 1; k++)
        draw.blade(start, up, side.turned(up, 0.28 * k), reach, 0.0067, rise * 0.23, 0.013, leaf,
                   {.shape = 0.64, .rows = 4, .cols = 2, .torsion = k * 0.56});
    }
  }
}

void Glade::nodding(const V3& top, double angle, bool closed) {
  // Fruiting stalks straighten as the seed head matures.
  if (dry) return bell(top, angle, closed);
  const V3 dir = radial(angle);
  const double reach = radius * (pasque ? 1.67 : 2.43);
  V3 previous = top;
  for (int j = 1; j <= 7; j++) {
    const double t = j / 7.0;
    const V3 next = top + dir * (reach * (0.5 - 0.5 * cos(t * PI))) + up * (reach * (0.76 * t + 0.383 * sin(PI * t)));
    stalk(previous, next, pasque ? 0.008 : 0.0028);
    if (pasque) {
      for (int k = 0; k < 10; k++)
        draw.blade(previous.lerp(next, k / 10.0), up, radial(k * turn), 0.016, 0.0011, 0.014, 0.005, silk,
                   {.rows = 2, .cols = 1});
    }
    previous = next;
  }
  bell(previous, angle, closed);
}

void Glade::spurgeHead(const V3& top, double angle) {
  const double r = radius;
  // A whorl of narrow rays, each forking between paired yellow bracts.
  for (int j = 0; j < petals; j++) {
    const double a = angle + 2 * PI * j / petals;
    const double reach = 0.114 * vary(0.88);
    const V3 fork = top + radial(a) * reach + up * (0.078 * vary(0.92));
    stalk(top, fork, 0.0022);
    draw.blade(top, up, radial(a), 0.123, 0.016, 0.026, 0.016, leaf, {.rows = 5, .cols = 2});
    for (int sign : {-1, 1}) {
      const double b = a + sign * 1.19;
      draw.blade(fork, up, radial(b), r * 1.42, r * 0.72, r * 0.57, -0.24 * r, tips, {.rows = 5, .cols = 2});
      const V3 end = fork + radial(b) * 0.022 + up * 0.037;
      stalk(fork, end, 0.0015);
      for (int side : {-1, 1})
        draw.blade(end, up, radial(b + side * PI / 2), r * (buds ? 0.56 : 1.13), r * 0.83,
                   r * (buds ? 1.02 : 0.59), -0.21 * r, tips * 1.19,
                   {.shape = 0.42, .fold = 0.34, .flare = -0.57, .rows = 5});
      const V3 cup = end + up * (0.24 * r);
      draw.bead(cup, up, 0.412 * r, 0.47 * r, stem, 6, 3);
      if (!buds && !dry) {
        for (int k = 0; k < 4; k++) {
          const V3 gland = cup + radial(b + k * PI / 2) * (0.39 * r) + up * (0.26 * r);
          draw.bead(gland, up, 0.173 * r, 0.129 * r, core, 4, 2);
        }
      }
    }
  }
}

void Glade::spray(const V3& top, double angle) {
  if (spurge) return spurgeHead(top, angle);
  if (pasque || columbine) return nodding(top, angle);
  if (runner || (pink && !cluster)) return bloom(top, angle, 1.54);
  const Colour bract = Colour("#532b35").lerp(straw, fade);
  for (int j = 0; j < 9; j++)
    draw.blade(top, up, radial(angle + j * turn), 0.026, 0.008, 0.037, -0.009, bract,
               {.flare = -0.65, .rows = 5, .cols = 2, .tip_colour = straw * 0.49});
  for (int j = 0; j < 6; j++) {
    const double a = angle + j * turn;
    const double reach = radius * (0.32 * sqrt(j));
    const V3 end = top + radial(a) * reach + up * (radius * 0.7 * vary());
    stalk(top, end, 0.0019);
    const double rise = 2.84 / (1 + j) * vary(1.84);
    bloom(end, a, rise, j >= 3);
  }
}

void Glade::basalLeaves(const V3& root, double a) {
  if (spurge) return;
  const int number = pink ? 7 : 3;
  for (int j = 0; j < number; j++) {
    const double angle = a + j * turn;
    const double scale = vary(0.85);
    const double rise = random();
    if (pink) {
      draw.blade(root, up, radial(angle), blade_length * scale, blade_width, 0.044 + 0.18 * rise, 0.062, leaf,
                 {.rows = 7, .cols = 2, .torsion = sin(angle)});
    } else if (pasque) {
      ruff(root, angle, scale * blade_length, blade_width, 0.114 + rise * 0.24);
    } else {
      foliage(root, angle, scale, 0.44 + rise * (runner ? 1.16 : 0.73));
    }
  }
}

void Glade::spurgeLeaves(const V3& previous, const V3& joint, int j, double t, double a, double angle) {
  for (int k = 0; k < 4; k++) {
    const V3 base = previous.lerp(joint, 0.25 * (1 + k));
    const double length = blade_length * vary();
    const double width = blade_width * vary();
    const Colour colour = leaf * vary(0.92);
    draw.blade(base, up, radial(a + (j * 4 + k) * turn), length, width, 0.083 * t, 0.017, colour,
               {.rows = 5, .cols = 2, .torsion = k * 0.37});
  }
  if (j == 6 || j == 9) {
    const V3 tip = joint + radial(angle) * 0.134 + up * 0.17;
    stalk(joint, tip, 0.003);
    for (int k = 0; k < 18; k++)
      draw.blade(joint.lerp(tip, k / 18.0), up, radial(angle + k * turn), 0.059, 0.004, 0.071, 0.012, leaf,
                 {.rows = 4, .cols = 2});
  }
}

void Glade::grow() {
  const double density = p.density * (p.variant == "sparse" ? 0.5 : p.variant == "peak" ? 1.3 : 1);
  const int count = density ? max(1, int(rounded(s.number("stems") * density))) : 0;
  const double phase = random() * 2 * PI;
  const double drift = p.variant == "windswept" ? p.spread * 0.17 : 0;
  const int nodes = spurge ? 14 : 6;
  const double girth = pasque ? 0.009 : pink ? 0.0031 : 0.0056;
  for (int i = 0; i < count; i++) {
    const double a = phase + i * turn + random() * 0.43;
    const V3 dir = radial(a);
    const double spread = p.spread * sqrt((i + 0.16) / count);
    const double height = s.number("stature") * (i ? 0.641 + 0.34 * random() : 1);
    const V3 root = dir * (spread * (runner ? 0.48 : 0.087));
    const V3 bow = radial(a + PI / 2) * ((random() - 0.5) * 0.136);
    const double reach = spread * (runner ? 0.091 : pink ? 0.56 : 0.45);
    if (runner) {
      V3 middle = root * 0.51 + bow;
      middle.y = 0.026;
      stalk({}, middle, 0.006);
      stalk(middle, root, 0.005);
      foliage(middle, a + PI / 2, 0.74, 0.91);
    }
    basalLeaves(root, a);
    V3 previous = root;
    for (int j = 1; j <= nodes; j++) {
      const double t = j == nodes ? 1 : (j + 0.43 * (random() - 0.5)) / nodes;
      V3 joint = root + dir * (reach * (t + 0.21 * sin(t * PI))) + up * (height * t) + bow * sin(PI * t);
      joint.x += p.lean * joint.y + drift * t * t;
      const double angle = a + j * (pink ? PI / 2 : turn);
      const double scale = (1 - t * 0.72) * vary();
      const double width = girth * (1 - 0.56 * t);
      stalk(previous, joint, width, width * 0.94);
      if (spurge) spurgeLeaves(previous, joint, j, t, a, angle);
      previous = joint;
      if (j == nodes) break;
      if (pink) {
        for (double b : {angle, angle + PI})
          draw.blade(joint, up, radial(b), blade_length * scale * 0.65, blade_width * scale, 0.102 * scale, 0.022,
                     leaf, {.rows = 6, .cols = 2, .torsion = sin(b)});
      } else if (pasque && j == 5) {
        for (int k = 0; k < 4; k++) ruff(joint, a + k * PI / 2, 0.139, 0.054, 0.14);
      } else if ((columbine || buttercup) && j < 4) {
        foliage(joint, angle, scale * 0.77, 0.52);
      }
      if (cluster || cinquefoil || spurge || pasque || j < 3 || j > 4) continue;
      const double distance = p.spread * 0.225 * vary();
      const double lift = height * (0.23 + 0.146 * random());
      const V3 end = joint + radial(angle) * distance + up * lift;
      const V3 elbow = joint.lerp(end, 0.54) + radial(angle) * (0.024 * sin(angle + a));
      stalk(joint, elbow, 0.0031);
      stalk(elbow, end, 0.0023);
      const bool closed = j == 3 && i % 2 == 1;
      if (columbine) {
        nodding(end, angle, closed);
      } else {
        const double rise = 0.48 + random() * 1.31;
        bloom(end, angle, rise, closed);
      }
    }
    spray(previous, a);
  }
}

}  // namespace

void drawCzGlades(const Recipe& p, const Row& s, Sink& sink, Random& random, bool is_picture) {
  // A stalk should still span one texel in a half-resolution atlas view.
  const double line = is_picture ? max(0.91, 2.48 * s.number("spread")) / p.resolution : 0;
  Glade{p, s, random, Surfaces(sink, p), line}.grow();
}

}  // namespace treegen
