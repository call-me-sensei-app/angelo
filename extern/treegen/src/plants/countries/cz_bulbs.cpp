// Czech bulbs and rhizomes. Ported from plants/countries/cz-bulbs.js.
#include "plants/flowers.hpp"

#include "plants/flower_parts.hpp"

namespace treegen {
namespace {

using std::abs, std::cos, std::max, std::min, std::pow, std::sin, std::sqrt;

// The bulbs measure bearings in the frame of an upright stalk, starting along negative Z.
const Frame radial(up);

struct BulbStem {
  const Recipe& p;
  int index, count;
  bool seal;
  double angle, spread, height;
  V3 dir = radial(angle), side = radial(angle + PI / 2);
  double bend = 0.14 * p.variation * spread * sin(angle);

  V3 operator()(double t) const {
    const double distance = seal ? p.spread * (0.95 * pow(t, 1.79) - 0.47) : spread * (0.32 + 0.254 * square(t));
    V3 point = dir * distance + side * (bend * sin(t * PI));
    if (seal) point += side * (0.252 * ((index + 0.5) / count - 0.5));
    point.y = height * (seal ? sin(1.92 * t) : t);
    point.x += p.lean * point.y;
    if (p.variant == "windswept") point.x += (0.158 * p.spread - 0.2 * point.x) * t * t;
    return point;
  }
};

struct Sample {
  V3 point;
  Colour colour;
};

struct Bulbs {
  const Recipe& p;
  FlowerRow s;
  Surfaces draw;
  Random& random;
  double line;
  bool buds = p.variant == "buds", dry = p.variant == "dry";
  bool seal = s.form == "seal";
  double fade = dry ? 0.9 : p.variant == "faded" ? 0.47 : 0;
  Colour straw{"#bd9d62"}, ivory{"#fff5d8"};
  Colour leaf = Colour(p.leaf).lerp(straw, fade);
  Colour stalk = leaf.lerp(Colour("#c2cf76"), 0.18);
  Colour tips = Colour(p.tips).lerp(Colour("#d3ab86"), fade);
  Colour core = s.core.lerp(straw, fade);
  double r = s.size;

  double vary() { return 1 + (random() - 0.5) * p.variation * 0.45; }
  void twig(const V3& from, const V3& to, double width) {
    draw.tube(from, to, max(width, line), max(0.87 * width, line), stalk, 5);
  }
  void sheet(int rows, int cols, int panel, const auto& sample);
  V3 hook(const V3& base, const V3& dir, double reach, double rise, double arch, double width);
  bool resting(const V3& base, const V3& axis, bool closed = false);
  void stamen(const V3& base, const V3& axis, const V3& side, double reach, double rise, double size,
              const Colour& colour);
  void star(const V3& base, const V3& axis, double angle, bool closed);
  void bell(const V3& base, const V3& axis, bool closed);
  void fan(const BulbStem& stem, int blades, double reach);
  void martagon(const BulbStem& stem);
  void snowflake(const BulbStem& stem);
  void gagea(const BulbStem& stem);
  void valley(const BulbStem& stem);
  void mayLily(const BulbStem& stem);
  void solomon(const BulbStem& stem);
  void iris(const BulbStem& stem);
  void drumstick(const BulbStem& stem);
  void panicle(const BulbStem& stem);
  void grow();
};

// The parametric sheets use a slightly tighter inset than Surfaces::vertex in the same atlas panels.
void Bulbs::sheet(int rows, int cols, int panel, const auto& sample) {
  Sink& sink = draw.sink();
  for (int j = 0; j <= rows; j++) {
    const double t = double(j) / rows;
    for (int i = 0; i <= cols; i++) {
      const double u = double(i) / cols;
      const auto [point, colour] = sample(t, 2 * u - 1);
      sink.vertex(point * p.height, up, 0.514 + 0.25 * (panel % 2) + 0.222 * u,
                  0.514 + 0.25 * (panel >> 1) + 0.222 * t, colour);
      if (i && j) draw.stitch(sink.count - 1, uint32_t(cols));
    }
  }
}

V3 Bulbs::hook(const V3& base, const V3& dir, double reach, double rise, double arch, double width) {
  V3 last = base;
  for (int i = 1; i <= 5; i++) {
    const double t = i / 5.0;
    const V3 next = base + dir * (reach * t) + up * (rise * t + arch * sin(PI * t));
    twig(last, next, width);
    last = next;
  }
  return last;
}

bool Bulbs::resting(const V3& base, const V3& axis, bool closed) {
  if (dry) {
    draw.bead(base + axis * (0.24 * r), axis, 0.18 * r, 0.29 * r, straw, 8, 4, "ribbed");
  } else if (closed || buds) {
    draw.bead(base + axis * (0.42 * r), axis, 0.196 * r, 0.46 * r, leaf.lerp(tips, buds ? 0.32 : 0.73),
              8, 5, "almond");
  }
  return dry || closed || buds;
}

void Bulbs::stamen(const V3& base, const V3& axis, const V3& side, double reach, double rise, double size,
                   const Colour& colour) {
  const V3 tip = base + axis * rise + side * reach;
  draw.tube(base, tip, size * 0.27, size * 0.2, ivory, 4);
  draw.bead(tip, axis, size * 0.51, size, colour, 5, 3);
}

// Free tepals turn almost back onto the flower stalk. Panel two adds lily spotting.
void Bulbs::martagon(const BulbStem& stem) {
  for (int tier = 0; tier < 4; tier++) {
    const int n = 7 - tier;
    for (int i = 0; i < n; i++) {
      const V3 dir = radial(stem.angle + tier * turn + i * 2 * PI / n);
      const double length = s.blade_length * (1 - 0.13 * tier) * vary();
      const V3 base = stem(0.185 + tier * 0.128 + 0.01 * random());
      const double rise = length * (-0.12 + random() * 0.77);
      const Colour tint = leaf * vary();
      draw.blade(base, up, dir, length, s.blade_width * length / s.blade_length, rise, length * 0.26, tint,
                 {.flare = 0.24, .torsion = 0.72 * sin(i + stem.angle)});
    }
  }
  for (int i = 0; i < 7; i++) {
    const V3 dir = radial(stem.angle + i * turn);
    const V3 joint = stem(0.65 + i * 0.058);
    draw.blade(joint, up, dir, 0.034, 0.006, 0.039, 0.01, leaf, {.rows = 5, .cols = 2});
    const double reach = (0.094 - i * 0.008) * vary();
    const V3 base = hook(joint, dir, reach, 0.017, dry ? 0.002 : 0.027, 0.002);
    const V3 axis = (dir + up * (dry ? 4 : -2.4)).normalized();
    if (resting(base, axis, i > 4)) continue;
    const Frame around(axis);
    for (int k = 0; k < s.count; k++) {
      const V3 side = around(stem.angle + k * PI / 3), across = side.cross(axis);
      sheet(12, 6, 2, [&](double t, double x) {
        const double w = 0.234 * (0.02 + pow(sin(PI * t), 0.68));
        const double arc = t * 3.96;
        const V3 point = base + axis * (r * (0.59 - 0.31 * w * x * x) * sin(arc)) +
                         side * (r * (0.41 * (1 - cos(arc)) + 0.089 * t + 0.31 * w * x * x * cos(arc))) +
                         across * (r * w * x);
        Colour colour = tips * (0.84 + 0.29 * t);
        if (t > 0.15 && t < 0.77 && sin(35 * t + 17 * x + k) > 0.8) colour *= 0.34;
        return Sample{point, colour};
      });
      stamen(base, axis, side, 0.345 * r, (0.95 + 0.065 * cos(k * 3)) * r, 0.149 * r, core);
    }
    draw.tube(base, base + axis * (1.16 * r), 0.055 * r, 0.03 * r, ivory);
  }
}

void Bulbs::snowflake(const BulbStem& stem) {
  draw.blade(stem(0.94), up, radial(stem.angle + PI), 0.028, 0.016, 0.109, 0.028, leaf, {.tip_colour = straw});
  const V3 end = hook(stem(1), stem.dir, 0.107, -0.045, 0.048, 0.006);
  const V3 axis = (stem.dir - up * 3.2).normalized();
  const V3 base = end + axis * (0.37 * r);
  draw.bead(end + axis * (0.174 * r), axis, 0.217 * r, 0.272 * r, stalk, 10, 5);
  if (dry || resting(base, axis)) return;
  const Frame around(axis);
  for (int i = 0; i < s.count; i++) {
    const V3 side = around(i * PI / 3), across = side.cross(axis);
    sheet(12, 8, 1, [&](double t, double x) {
      const double w = 0.357 * (0.02 + pow(sin(PI * t), 0.49));
      const double height = 0.54 * t + 0.258 * sin(PI * t) - 0.32 * w * x * x + 0.15 * pow(t, 9);
      const V3 point = base + axis * (r * t) + across * (w * x * r) + side * (r * height);
      const double spot = std::hypot((t - 0.84) * 7.6, x * 2.3);
      return Sample{point, (tips * (0.84 + 0.17 * t)).lerp(core, clamp(1.9 - 1.7 * spot))};
    });
    stamen(base, axis, side, 0.135 * r, 0.612 * r, 0.111 * r, Colour("#edb41f"));
  }
}

void Bulbs::star(const V3& base, const V3& axis, double angle, bool closed) {
  if (resting(base, axis, closed)) return;
  const bool may = s.form == "mayLily", yellow = s.form == "gagea";
  const Frame around(axis);
  for (int i = 0; i < s.count; i++) {
    const V3 side = around(angle + 2 * PI * i / s.count);
    const double width = may ? 0.27 : yellow ? 0.183 : i % 2 ? 0.22 : 0.12;
    draw.blade(base, axis, side, r, width * r, (may ? -0.19 : 0.222) * r, -0.073 * r, tips,
               {.panel = 1, .shape = 0.57, .fold = 0.42, .flare = yellow ? 0.26 : 0, .rows = 5, .cols = 2});
    stamen(base, axis, side, 0.293 * r, r * (may ? 0.56 : 0.39), 0.124 * r, core);
  }
  const V3 end = base + axis * ((may || yellow ? 0.43 : 1.06) * r);
  draw.tube(base, end, 0.061 * r, 0.027 * r, yellow ? stalk : ivory, 5);
}

void Bulbs::gagea(const BulbStem& stem) {
  // The folded basal blade closes into a hood at the apex.
  const double length = s.blade_length * vary();
  draw.blade(stem(0), radial(stem.angle + 1.52), up, length, s.blade_width, 0.332, -0.095, leaf,
             {.shape = 0.24, .fold = 0.84, .rows = 12, .torsion = 0.4});
  const V3 end = stem(1);
  for (int k = 0; k < 2; k++)
    draw.blade(end, up, radial(stem.angle + k * PI), 0.21 - k * 0.09, 0.029, 0.208 - 0.08 * k, 0.06, leaf);
  for (int i = 0; i < 5; i++) {
    const V3 side = radial(stem.angle + i * turn);
    const double reach = (0.146 - i * 0.028) * vary();
    const V3 base = end + side * reach + up * (0.12 + 0.032 * i);
    twig(end, base, 0.0039);
    star(base, (side + up * (0.65 + i * 0.38)).normalized(), stem.angle, i == 4);
  }
}

// Fused bells share six teeth but have different profiles and proportions.
void Bulbs::bell(const V3& base, const V3& axis, bool closed) {
  if (dry || closed || buds) {
    const double size = (seal ? 0.24 : 0.41) * r;
    const Colour berry(seal ? "#252749" : "#d43a19");
    draw.bead(base + axis * size, axis, size, size * (dry ? 1 : 1.26), dry ? berry : tips.lerp(stalk, 0.38), 8, 5);
    return;
  }
  constexpr double tube[] = {0.07, 0.17, 0.19, 0.147, 0.14, 0.15, 0.17, 0.23};
  constexpr double globe[] = {0.07, 0.32, 0.44, 0.48, 0.45, 0.38, 0.32, 0.46};
  const auto& profile = seal ? tube : globe;
  const Frame around(axis);
  sheet(7, 18, 1, [&](double t, double x) {
    const double tooth = 0.5 + 0.5 * cos(6 * PI * x);
    const V3 point = base + axis * (r * (t - 0.205 * pow(t, 7) * (1 - tooth))) +
                     around(PI * x) * (r * profile[int(rounded(7 * t))] * (1 - 0.29 * pow(t, 7) * (1 - tooth)));
    Colour colour = tips * (0.79 + 0.23 * sin(t * 2.4));
    if (seal) colour = colour.lerp(core, pow(t, 5));
    return Sample{point, colour};
  });
  draw.bead(base + axis * (0.47 * r), axis, r * (seal ? 0.09 : 0.24), 0.18 * r, seal ? ivory : core, 6, 3);
}

void Bulbs::valley(const BulbStem& stem) {
  for (int side : {-1, 1}) {
    const V3 dir = radial(stem.angle + side * 1.72);
    const V3 base = stem(0.19) + dir * 0.029;
    draw.tube(stem(0), base, 0.017, 0.008, leaf);
    const double reach = 0.392 * vary();
    const Colour tint = leaf * vary();
    draw.blade(base, up, dir, reach, s.blade_width, s.blade_length * (0.82 + side * 0.1), 0.148, tint,
               {.shape = 0.94, .fold = 0.31, .rows = 12, .cols = 8, .torsion = side * 0.23});
  }
  for (int i = 0; i < s.count; i++) {
    const V3 joint = stem(0.56 + 0.44 * i / (s.count - 1));
    const V3 dir = radial(stem.angle + (i % 2 ? 0.42 : -0.42));
    const double reach = 0.101 * vary();
    const V3 base = hook(joint, dir, reach, -0.02, 0.026, 0.003);
    bell(base, (dir - up * 4).normalized(), i == s.count - 1);
  }
}

void Bulbs::mayLily(const BulbStem& stem) {
  for (int i = 0; i < 2; i++) {
    const V3 joint = stem(0.481 + 0.166 * i);
    const V3 dir = radial(stem.angle + i * 2.92), across = dir.cross(up);
    const V3 base = joint + dir * 0.04 + up * 0.045;
    twig(joint, base, 0.006);
    const double size = (1 - i * 0.26) * vary();
    sheet(12, 10, 0, [&](double t, double x) {
      // Two rounded lobes run back past the petiole insertion.
      const double lobe = 0.286 * sin(2.45 * abs(x)) * pow(1 - t, 5);
      const double w = (0.137 + 0.89 * pow(sin(PI * (0.13 + 0.87 * t)), 0.87) - 0.13 * t) * (1.21 - 0.59 * t);
      const double rise = 0.195 * t + 0.063 * sin(PI * t) + 0.04 * x * x + 0.072 * w * x - 0.095 * lobe;
      const V3 point = base + dir * (s.blade_length * size * (t - lobe)) + across * (x * s.blade_width * w * size) +
                       up * (size * rise);
      return Sample{point, leaf * (0.87 + 0.18 * t + 0.13 * cos(29 * x))};
    });
  }
  for (int j = 0; j < 6; j++) {
    const V3 joint = stem(0.817 + 0.0366 * j);
    const int n = 2 + j % 2;
    for (int k = 0; k < n; k++) {
      const V3 dir = radial(stem.angle + j * turn + k * 2 * PI / n);
      const V3 axis = (dir + up * (0.42 + j * 0.17)).normalized();
      const V3 base = joint + axis * (0.04 * vary());
      twig(joint, base, 0.0027);
      if (dry) draw.bead(base, axis, 0.019, 0.021, Colour("#cf4325"));
      else star(base, axis, stem.angle, j > 4);
    }
  }
}

void Bulbs::solomon(const BulbStem& stem) {
  for (int i = 0; i < s.count; i++) {
    const V3 joint = stem(0.305 + 0.695 * i / (s.count - 1));
    const int sign = i % 2 ? 1 : -1;
    const V3 dir = radial(stem.angle + sign * (1.17 - 0.054 * i));
    const double size = (1 - 0.035 * i) * vary();
    const Colour tint = leaf * vary();
    draw.blade(joint, up, dir, s.blade_length * size, s.blade_width * size, 0.134 - 0.017 * i, 0.068, tint,
               {.shape = 0.76, .fold = 0.28, .flare = -0.31, .torsion = 0.47 * sign});
    if (i == 0 || i > 7) continue;
    const V3 fork = joint + dir * 0.021 - up * 0.034;
    twig(joint, fork, 0.0032);
    const int n = 2 + i % 3;
    for (int k = 0; k < n; k++) {
      const V3 side = radial(stem.angle + k * 2 * PI / n);
      const V3 base = fork + side * 0.018 + up * (-0.024 * vary());
      twig(fork, base, 0.0019);
      bell(base, (side - up * 5).normalized(), i > 6);
    }
  }
}

void Bulbs::iris(const BulbStem& stem) {
  for (int i = 0; i < 3; i++)
    draw.blade(stem(0.21 + i * 0.224), up, radial(stem.angle + i * PI), 0.08, s.blade_width, 0.235 - 0.041 * i,
               0.03, leaf);
  const V3 joint = stem(7.0 / 9);
  for (int i = 0; i < 3; i++) {
    const V3 dir = radial(stem.angle + i * 2 * PI / 3);
    const V3 base = stem(1) + dir * (i ? 0.063 : 0.016) + up * (i ? -0.082 : 0.026);
    const V3 spathe = base - up * 0.037;
    twig(joint, spathe, 0.0029);
    twig(spathe, base, 0.003);
    for (int sign : {-1, 1})
      draw.blade(spathe, dir, up, 0.066, 0.008, sign * 0.014, sign * 0.009, stalk, {.tip_colour = straw});
    if (resting(base, up, i == 2)) continue;
    for (int j = 0; j < s.count; j++) {
      const double angle = stem.angle + i + j * 2 * PI / 3;
      const V3 side = radial(angle), across = side.cross(up);
      draw.blade(base, radial(angle + PI / 3), up, r, 0.205 * r, 0.383 * r, 0.17 * r, tips,
                 {.panel = 1, .flare = 0.71, .ripple = 0.107, .rows = 10, .torsion = 0.62});
      draw.blade(base, up, side, 0.58 * r, 0.145 * r, 0.377 * r, 0.11 * r, tips * 1.39,
                 {.panel = 1, .notch = 0.14, .flare = 0.8, .rows = 7});
      sheet(11, 14, 2, [&](double t, double x) {
        const double w = 0.358 * (0.025 + pow(sin(PI * t), 0.57)) * (0.29 + 1.377 * t);
        V3 point = base + side * (r * (t + 0.11 * sin(PI * t))) + across * (r * w * x);
        point.y += r * (0.32 * sin(PI * t) - 0.33 * pow(t, 3) + w * (0.215 * x * x + 0.06 * sin(17 * x + 9 * t)));
        const double stripe = max(0.0, 1 - pow(t + 0.34 * abs(x), 3));
        const double vein = pow(cos(11 * x + 1.34 * sin(4 * t + x)), 6);
        return Sample{point, tips.lerp(core, pow(stripe, 1.45)) * (1 - vein * 0.71)};
      });
    }
  }
}

void Bulbs::drumstick(const BulbStem& stem) {
  const V3 mid = stem(1) + up * (1.06 * r);
  for (int sign : {-1, 1})
    draw.blade(stem(1), up, radial(stem.angle + sign * PI / 2), 0.86 * r, 0.32 * r, 0.14 * r, -0.24 * r, straw);
  if (buds) return draw.bead(mid, up, 0.76 * r, 1.15 * r, stalk, 12, 7, "ribbed");
  draw.bead(mid, up, 0.8 * r, 1.08 * r, tips * 0.52, 12, 7);
  for (int i = 0; i < s.count; i++) {
    const double t = (i + 0.5) / s.count, y = 2 * t - 1;
    const V3 axis = radial(stem.angle + turn * i) * sqrt(1 - y * y) + up * y;
    const V3 point = mid + axis * (0.923 * r * (0.983 + 0.045 * sin(stem.angle + i))) +
                     up * (r * (0.34 * y - 0.083 * y * y));
    const Colour colour = dry ? straw : stalk.lerp(tips, min(1.0, t * 4.9)) * (0.93 + 0.23 * sin(i));
    draw.bead(point, axis, 0.262 * r, 0.337 * r, colour, 5, 3);
    if (!dry && t > 0.29) {
      const V3 tip = point + axis * (0.46 * r);
      draw.tube(point, tip, 0.042 * r, 0.025 * r, core, 3);
      draw.bead(tip, axis, 0.054 * r, 0.07 * r, core, 3, 2);
    }
  }
}

void Bulbs::panicle(const BulbStem& stem) {
  for (int i = 0; i < 5; i++) {
    const V3 joint = stem(0.54 + 0.081 * i), dir = radial(stem.angle + i * turn);
    const int n = i == 4 ? 4 : 5 - i;
    V3 last = joint;
    for (int j = 1; j <= n; j++) {
      const double t = double(j) / n;
      const V3 next = i == 4 ? stem(0.864 + 0.136 * t)
                             : joint + dir * ((0.196 - i * 0.031) * t) + up * ((0.26 - 0.041 * i) * pow(t, 1.42));
      if (i != 4) twig(last, next, 0.0018);
      last = next;
      const V3 axis = (radial(stem.angle + i * turn + j * 2.28) + up * (pow(t, 3) + 0.26)).normalized();
      const V3 base = next + axis * (0.035 * vary());
      twig(next, base, 0.0014);
      star(base, axis, stem.angle, j == n || j == 2);
    }
  }
}

void Bulbs::fan(const BulbStem& stem, int blades, double reach) {
  const bool onion = s.form == "drumstick", sword = s.form == "iris";
  BladeStyle style{.shape = sword ? 0.39 : 0.238, .fold = 0.39, .flare = -0.33, .rows = 10};
  if (onion) style.tip_colour = straw;
  for (int j = 0; j < blades; j++) {
    const double age = (j + 0.5) / blades;
    const V3 dir = radial(stem.angle + j * (sword ? PI + 0.074 : turn));
    const double rise = s.blade_length * (1 - age * (sword ? 0.34 : 0.62)) * vary();
    const V3 base = stem(onion ? 0.058 * j : 0.006);
    const Colour tint = leaf * vary();
    style.torsion = 0.68 * sin(stem.angle + j);
    draw.blade(base, dir, up, rise, max(s.blade_width, line * 0.82), reach * age, -reach * age * 0.25, tint, style);
  }
}

void Bulbs::grow() {
  // Stem radius, inflorescence and optional basal fan.
  struct Habit {
    std::string_view form;
    double girth;
    void (Bulbs::*shoot)(const BulbStem&);
    int blades = 0;
    double reach = 0;
  };
  static constexpr Habit habits[] = {
      {"lily", 0.004, &Bulbs::martagon},
      {"vernum", 0.011, &Bulbs::snowflake, 5, 0.39},
      {"gagea", 0.006, &Bulbs::gagea},
      {"convallaria", 0.006, &Bulbs::valley},
      {"mayLily", 0.006, &Bulbs::mayLily},
      {"seal", 0.006, &Bulbs::solomon},
      {"iris", 0.004, &Bulbs::iris, 10, 0.258},
      {"drumstick", 0.0032, &Bulbs::drumstick, 4, 0.195},
      {"anthericum", 0.0028, &Bulbs::panicle, 11, 0.264},
  };
  const Habit& habit = *std::ranges::find(habits, s.form, &Habit::form);
  const double scale = p.variant == "sparse" ? 0.5 : p.variant == "peak" ? 1.4 : 1;
  const int count = p.density ? max(1, int(rounded(*s.stems * p.density * scale))) : 0;
  const double phase = random() * 2 * PI;
  const Colour colour = stalk;
  const auto radius = [&](double t) {
    return max(line, habit.girth * (1 - 0.4 * t));
  };
  const double stature = *s.stature;
  const int steps = seal ? 18 : 9;
  for (int i = 0; i < count; i++) {
    const double angle = phase + i * (seal ? 0.78 : turn) + random() * 0.247;
    const double spread = p.spread * sqrt((i + 0.64) / count);
    const double height = stature * (1 - 0.19 * random()) * (buds ? 0.87 : 1);
    const BulbStem stem{p, i, count, seal, angle, spread, height};
    for (int j = 0; j < (s.form == "iris" ? 7 : steps); j++) {
      const double t = double(j) / steps, next = double(j + 1) / steps;
      draw.tube(stem(t), stem(next), radius(t), radius(next), colour);
    }
    if (habit.blades) fan(stem, habit.blades, habit.reach);
    (this->*habit.shoot)(stem);
  }
}

}  // namespace

void drawCzBulbs(const Recipe& p, const Row& s, Sink& sink, Random& random, bool is_picture) {
  // Keep the fine pedicels attached in half-resolution atlas cells.
  const double line = is_picture ? 1.36 * std::max(1.0, 2 * s.number("spread")) / p.resolution : 0;
  Bulbs{p, FlowerRow(s), Surfaces(sink, p), random, line}.grow();
}

}  // namespace treegen
