// Wildflowers of sunny banks and meadows. Ported from plants/countries/uk-sunny.js.
#include "plants/directions.hpp"
#include "plants/flowers.hpp"
#include "plants/surfaces.hpp"
#include "table.hpp"

namespace treegen {
namespace {

using std::cos, std::max, std::pow, std::sin, std::sqrt;

const Frame radial(up);

V3 at(const V3& base, double angle, double reach, double rise) {
  return base + radial(angle) * reach + up * rise;
}

struct SunnyPlant {
  const Recipe& p;
  const Row& s;
  Random& random;
  Surfaces draw;
  bool is_picture;

  const bool marsh = s.is("form", "cinquefoil");
  const bool sax = s.is("form", "saxifrage"), heart = s.is("form", "celandine");
  const bool runner = s.is("form", "runner"), tall = s.is("form", "loosestrife");
  const bool wort = s.is("form", "perforate");
  const double blade_length = s.number("bladeLength"), blade_width = s.number("bladeWidth");
  const double size = s.number("size");
  const int count = int(s.number("count"));
  const bool dry = p.variant == "dry", buds = p.variant == "buds" || p.variant == "young";
  const double fade = dry ? 0.94 : p.variant == "faded" ? 0.49 : 0;
  const Colour leaf = Colour(p.leaf).lerp(Colour("#b5924d"), fade);
  const Colour tips = Colour(p.tips).lerp(Colour("#e4c596"), fade);
  const Colour core = Colour(s.text("core")).lerp(Colour("#77432a"), fade);
  const Colour stalk = leaf.lerp(Colour(marsh ? "#9b4442" : "#bfd96f"), marsh ? 0.58 : 0.25);
  const Colour gland{"#532511"}, pollen{marsh ? "#d48372" : "#ffce29"};

  // Both balanced cards and reduced closeups sample the projected atlas.
  const double line = is_picture ? 2.25 * s.number("spread") * (1 / (p.resolution - 8)) : 0;
  const double girth = runner ? 0.014 : sax || heart ? 0.009 : marsh ? 0.006 : 0.003;

  double width(double factor) const { return max(girth * factor, line); }
  double vary(double range = 0.5) { return 1 + (random() - 0.5) * range * p.variation; }

  // Veins radiate from the petiole sinus. Saxifrage has short scallops, celandine
  // a pointed tip and two lobes that turn back.
  void fan(const V3& base, double a, double len, double half, double rise, const Colour& colour) {
    const int steps = heart ? 48 : 32;
    const V3 across = radial(a + PI / 2);
    Sink& sink = draw.sink();
    for (int row = 0; row <= 4; ++row) {
      const double t = 0.006 + 0.994 * row / 4;
      for (int i = 0; i <= steps; ++i) {
        const double u = 2.0 * i / steps - 1;
        const double angle = u * (heart ? 2.78 : 1.91);
        const double wave = cos(PI * u * (heart ? 7 : 8));
        const double radius = t * (1 + (heart ? 0.035 : 0.068) * wave) * (1 - 0.68 * u * u);
        const double x = radius * sin(angle) * (heart ? 1.23 : 1.46), y = radius * cos(angle);
        const double arch = 0.33 * t * (1 - t) + 0.14 * x * x + 0.021 * t * wave;
        const V3 point = at(base, a, len * y, rise * y + len * arch) + across * (x * half);
        Colour shade = colour * (0.84 + 0.17 * t + 0.12 * wave);
        if (heart && row == 3) shade = shade.lerp(stalk, 0.33 + 0.26 * sin(5 * angle + a));
        sink.vertex(point * p.height, up, 0.625 + 0.092 * x, 0.59 + 0.142 * y, shade);
        if (i && row) draw.stitch(sink.count - 1, uint32_t(steps));
      }
    }
  }

  void foliage(const V3& base, double a, double scale, double lift, const Colour& colour) {
    const double len = blade_length * scale * vary();
    const double half = blade_width * scale;
    const Colour shade = colour * vary(0.82);
    const double rise = len * lift;
    if (heart || sax || marsh) {
      const double petiole = heart ? 1.2 : sax ? 0.22 : 0.87;
      const V3 end = at(base, a, len * petiole, rise);
      draw.tube(base, end, width(0.53), width(0.36), stalk, 4);
      if (heart || sax) return fan(end, a, len, half, len * (0.77 * random() - 0.25), shade);
      // Separate pairs down a rachis on Comarum.
      const int pairs = scale < 0.64 ? 1 : 2;
      for (int j = -pairs; j <= pairs; ++j) {
        const int k = std::abs(j);
        const V3 joint = end.lerp(base, k * 0.31);
        const int sign = (j > 0) - (j < 0);
        const V3 axis = radial(a + sign * (0.71 + 0.28 * k));
        const double length = len * (1 - 0.14 * k);
        const double height = length * (0.59 * random() - 0.21);
        draw.blade(joint, up, axis, length, half * (1 - 0.1 * k), height, length * 0.17, shade,
                   {.serration = 0.24, .flare = 0.46, .rows = 16, .torsion = 0.58 * sin(j + a)});
      }
      return;
    }
    draw.blade(base, up, radial(a), len, half, rise, len * 0.124, shade,
               {.shape = tall ? 0.8 : runner ? 0.42 : 0.5, .flare = runner || tall ? -0.43 : -0.18,
                .ripple = tall ? 0.06 : 0, .rows = wort ? 8 : 10, .cols = wort && scale < 0.6 ? 2 : 4,
                .torsion = wort ? 0 : 0.6 * sin(a)});
    if (wort && !is_picture && !dry && scale > 0.6) {
      const Colour dot = shade.lerp(stalk, 0.95);
      for (int j = 1; j <= 6; ++j) {
        const double t = j / 8.0;
        V3 spot = at(base, a, len * t, rise * t + len * 0.496 * t * (1 - t) + 0.03 * half);
        spot += radial(a + PI / 2) * (half * 0.42 * sin(j * turn + a));
        draw.bead(spot, up, 0.038 * half, 0.022 * half, dot, 4, 2);
      }
    }
  }

  void foliage(const V3& base, double a, double scale, double lift) { foliage(base, a, scale, lift, leaf); }

  // Dark glands follow the folded, twisted ribbon across the penultimate row.
  void glands(const V3& base, const V3& axis, const Frame& around, double angle, double r, double length,
              double wide, double rise) {
    constexpr double t = 6.0 / 7;
    const double half = wide * r * (0.022 + pow(sin(PI * t), 0.69) * (1 + 0.68 * (t - 0.5)));
    const V3 mid = base + around(angle) * (length * t) + axis * (rise * t - 0.3 * r * t * (1 - t));
    for (double x : {-0.86, -0.44, 0.07}) {
      V3 dot = mid + around(angle - PI / 2) * (half * x * cos(0.24 * t * t));
      dot += axis * (half * (0.18 * x * x + x * sin(0.24 * t * t)));
      draw.bead(dot, axis, 0.019 * r, 0.022 * r, gland, 4, 2);
    }
  }

  void petals(const V3& base, const V3& axis, const Frame& around, double phase, double r, const Colour& colour) {
    const BladeStyle petal{.panel = 1, .ripple = 0.043, .rows = wort || tall || sax ? 7 : 11,
                           .cols = wort || tall ? 4 : 6};
    const int n = heart ? count + int(rounded(1.25 * sin(phase))) : count;
    for (int j = 0; j < n; ++j) {
      const double angle = phase + (j + 0.034 * sin(phase + j * turn)) * 2 * PI / n;
      const V3 dir = around(angle);
      const double length = r * (1 + 0.06 * cos(angle * 4));
      BladeStyle outer = petal;
      outer.tip_colour = colour;
      if (marsh) {
        outer.flare = -0.6;
        outer.shape = 0.93;
        draw.blade(base, axis, dir, length, 0.35 * r, 0.39 * r, -0.076 * r, core, outer);
        draw.blade(base, axis, around(angle + PI / 5), 0.51 * r, 0.112 * r, 0.29 * r, -0.09 * r, core, petal);
      } else {
        const double wide = heart ? 0.19 : wort ? 0.28 : tall ? 0.357 : sax ? 0.438 : 0.456;
        const double rise = r * ((runner ? 0.56 : sax ? 0.48 : wort ? 0.19 : 0.32) + 0.055 * cos(angle * 3));
        outer.shape = sax || heart || runner ? 0.47 : 0.69;
        outer.flare = tall ? 0.34 : 0.68;
        outer.torsion = wort ? 0.24 : 0.15;
        outer.ripple = wort ? 0 : 0.062;
        draw.blade(base, axis, dir, length, wide * r, rise, -0.075 * r, core, outer);
        if (wort && !is_picture) glands(base, axis, around, angle, r, length, wide, rise);
      }
    }
  }

  void bloom(const V3& base, double a, double scale = 1, bool late = false) {
    const double r = max(size, line * (wort ? 2.9 : 2.45)) * scale * vary(0.32);
    const double tilt = sax ? 0.25 : runner || heart || marsh ? 0.56 : 0.84;
    const V3 axis = (up + radial(a) * (tilt * vary(1.5))).normalized();
    const Frame around(axis);
    const double phase = random() * PI * 2;
    const bool closed = buds || late;
    const V3 centre = base + axis * (0.17 * r);
    draw.bead(base, axis, 0.23 * r, 0.21 * r, stalk, 6, 3);
    if (!sax) {
      const int sepals = heart ? 3 : 5;
      for (int j = 0; j < sepals; ++j) {
        const V3 dir = around(phase + (j + 0.5) * 2 * PI / sepals);
        draw.blade(base + axis * (-0.14 * r), axis, dir, r * (closed ? 0.27 : 0.58), 0.126 * r,
                   r * (closed ? 0.7 : 0.14), -0.049 * r, stalk, {.flare = -0.42, .rows = 4, .cols = 2});
      }
    }
    if (dry || closed) {
      const Colour coat = dry ? core : stalk.lerp(tips, marsh ? 0.64 : 0.24);
      const int lobes = dry && (heart || marsh) ? 11 : 1;
      for (int j = 0; j < lobes; ++j) {
        const V3 dir = (axis + around(j * turn) * (lobes > 1 ? 0.56 : 0)).normalized();
        constexpr double span = 0.34;
        draw.bead(base + dir * (r * span), dir, (lobes > 1 ? 0.132 : span) * r, span * r, coat, 7, 4,
                  dry && !runner ? "cone" : "ribbed");
      }
      return;
    }
    const Colour colour = tips * (1 + 0.12 * sin(phase));
    petals(base, axis, around, phase, r, colour);
    draw.bead(centre, axis, (marsh ? 0.28 : 0.19) * r, (marsh ? 0.24 : 0.145) * r, core, 8, 4);
    if (marsh || heart) {
      for (int j = 0; j < 22; ++j) {
        const double t = sqrt(j / 22.0);
        V3 seed = centre + around(turn * j) * ((marsh ? 0.25 : 0.17) * r * t);
        seed += axis * ((marsh ? 0.24 : 0.15) * r * sqrt(1 - t * t));
        draw.bead(seed, axis, 0.047 * r, 0.062 * r, core * 1.32, 5, 3);
      }
    }
    const int stamens = wort || heart || marsh ? 18 : sax ? 8 : 5;
    for (int j = 0; j < stamens; ++j) {
      const double angle = phase + (wort ? (j % 3) * 2 * PI / 3 + 0.46 * sin(j) : j * 2 * PI / stamens);
      const double reach = r * (wort ? 0.4 + 0.19 * cos(j * turn) : marsh || sax ? 0.36 : 0.248);
      const double height = r * ((wort ? 0.8 : 0.44) + 0.104 * sin(phase + j * turn));
      const V3 tip = base + around(angle) * reach + axis * height;
      draw.tube(base, tip, 0.019 * r, 0.011 * r, marsh ? tips : colour, 3);
      draw.bead(tip, axis, 0.039 * r, 0.052 * r, pollen, wort || sax ? 4 : 5, wort || sax ? 2 : 3);
    }
  }

  // Opposite forks form a broad, nearly level cyme in Hypericum. Each tier
  // of the loosestrife panicle is shorter than the one underneath.
  void spray(const V3& node, double a, double t, double height) {
    const double reach = (tall ? 0.29 * (1 - t) : 0.081) * vary();
    const double rise = height * (1 - t) * (tall ? 0.48 : 0.89) * vary(0.28);
    const V3 end = at(node, a, reach, rise);
    const V3 elbow = node.lerp(end, 0.49) + radial(a) * (reach * 0.21);
    draw.tube(node, elbow, width(0.69), width(0.48), stalk, 5);
    draw.tube(elbow, end, width(0.48), width(0.32), stalk, 4);
    foliage(elbow, a, 0.49, 0.47);
    if (wort) foliage(elbow, a + PI, 0.47, 0.59);
    bloom(end, a, 0.9, tall && t > 0.85);
    for (int k = 0; k < 3; ++k) {
      const V3 joint = elbow.lerp(end, k * 0.21);
      const double angle = a + (k % 2 ? 1 : -1) * (1.1 + k * 0.22);
      const V3 tip = at(joint, angle, size * (2.28 - k * 0.22), (end.y - joint.y) * 0.79);
      draw.tube(joint, tip, width(0.38), width(0.24), stalk, 4);
      const bool late = k == 2 && random() < 0.75;
      bloom(tip, angle, 0.85, late);
    }
  }

  void whorl(const V3& node, double angle, int j, double t, double height) {
    const int leaves = tall ? 3 : 2;
    for (int k = 0; k < leaves; ++k) {
      const double dir = angle + k * 2 * PI / leaves;
      const double lift = 0.1 + 0.34 * t + 0.27 * random();
      foliage(node, dir, 1.09 - 0.52 * t, lift);
      if (wort && j >= 4 && j < 11) {
        const double reach = 0.036 * vary();
        const double rise = 0.088 * vary();
        const V3 shoot = at(node, dir, reach, rise);
        draw.tube(node, shoot, width(0.47), width(0.31), stalk, 4);
        for (int m = 1; m <= 2; ++m) {
          const V3 joint = node.lerp(shoot, m / 2.0);
          for (int sign : {-1, 1}) foliage(joint, dir + sign * 1.26, 0.59 - 0.06 * m, 0.7);
        }
      }
      if ((wort && j >= 11 && j <= 13) || (tall && j >= 12 && j <= 14)) spray(node, dir, t, height);
    }
  }

  void grow() {
    const double density = p.density * (p.variant == "sparse" ? 0.5 : p.variant == "peak" ? 1.45 : 1);
    const int stems = density ? max(1, int(rounded(s.number("stems") * density))) : 0;
    const double phase = 2 * PI * random();
    const double drift = p.variant == "windswept" ? 0.14 * p.spread : 0;
    const int nodes = wort || tall ? 16 : runner ? 6 : 8;
    const double root = runner ? 0 : sax || heart ? 0.24 : 0.1;
    for (int i = 0; i < stems; ++i) {
      const double a = phase + i * turn + 0.29 * random();
      const double spread = p.spread * (runner ? 0.72 * vary() : sqrt((i + 0.24) / stems));
      const double height = s.number("stature") * (i ? 0.64 + (marsh ? 0.26 : 0.35) * random() : 1);
      const double bend = p.spread * 0.27 * (random() - 0.5);
      V3 prev = radial(a) * (spread * root);
      for (int j = 1; j <= nodes; ++j) {
        const double t = double(j) / nodes;
        const double extent = runner ? t : marsh || sax ? 0.56 * sin(t * PI / 2) : (heart ? 0.36 : 0.51) * t;
        V3 node = radial(a) * (spread * (root + extent));
        node.y = runner ? 0.046 + 0.027 * sin(a + j * 2) + 0.09 * pow(t, 4) : height * pow(t, marsh || sax ? 1.53 : 1);
        node += radial(a + PI / 2) * (bend * sin(t * PI));
        node.x += node.y * p.lean + drift * t * t;
        const double radius = width(1 - 0.53 * t);
        draw.tube(prev, node, width(1 - 0.53 * (j - 1) / nodes), radius, stalk, sax ? 4 : 6);
        prev = node;
        const double angle = a + j * (wort || sax ? PI / 2 : turn);
        if (runner) {
          for (int side : {-1, 1}) {
            const double lift = 0.37 + 0.57 * random();
            foliage(node, a + side * 1.43 + 0.22 * sin(j), 1 - 0.24 * t, lift);
          }
          if (j == 2 || j == 4 || (j == 5 && i % 2)) {
            const double dir = a + (j == 2 ? -1 : 1) * 1.23;
            const V3 tip = at(node, dir, 0.123, height * vary(0.41) - node.y);
            draw.tube(node, tip, width(0.68), width(0.49), stalk, 5);
            bloom(tip, dir, 1, j == 5);
          }
        } else if (heart || marsh) {
          if (j <= (heart ? 3 : 6)) foliage(node, angle, 1.29 - 0.93 * t, 0.14 + 0.97 * random());
          if (j == 1 && heart) foliage(node, angle + PI, 1.16, 0.22 + 0.33 * random());
          if (marsh && j >= 5 && j <= 7) {
            const V3 tip = at(node, angle, 0.13 * vary(), (height - node.y) * 0.54);
            draw.tube(node, tip, width(0.68), width(0.44), stalk, 5);
            bloom(tip, angle, 0.83, j == 7);
          }
        } else if (j < nodes) whorl(node, angle, j, t, height);
      }
      if (!runner) bloom(prev, a);
      if (sax) {
        const Colour bract = buds || dry ? leaf : leaf.lerp(tips, 0.68);
        for (int k = 0; k < 5; ++k) {
          const double dir = a + k * turn;
          const double reach = 0.065 * vary();
          const double rise = -0.041 * vary();
          const V3 tip = at(prev, dir, reach, rise);
          draw.tube(prev, tip, width(0.44), width(0.31), stalk, 4);
          foliage(tip, dir, 0.58, -0.33, bract);
          bloom(tip, dir, 0.89, k == 4);
        }
      }
    }
  }
};

}  // namespace

void drawUkSunny(const Recipe& p, const Row& s, Sink& sink, Random& random, bool is_picture) {
  SunnyPlant{p, s, random, Surfaces(sink, p), is_picture}.grow();
}

}  // namespace treegen
