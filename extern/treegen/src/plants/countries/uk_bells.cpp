// British bells, crocus and forget-me-not. Ported from plants/countries/uk-bells.js.
#include "plants/flowers.hpp"

#include "plants/flower_parts.hpp"

namespace treegen {
namespace {

using std::cos, std::max, std::pow, std::sin, std::sqrt;

// Follow the convex tepal with staggered pale checks so they survive projection.
void tepal(Surfaces& draw, const V3& base, const V3& axis, const V3& side, double r, const Colour& colour) {
  const V3 across = axis.cross(side);
  const Colour pink = colour.lerp(Colour("#ffd4ed"), 0.44);
  const auto half = [](double t) { return 0.263 * (0.022 + pow(sin(PI * t), 0.43)); };
  draw.blade(base, side, axis, r, 0.263 * r, 0.367 * r, 0.147 * r, colour,
             {.panel = 1, .shape = 0.43, .fold = -0.31, .rows = 16, .cols = 8, .tip_colour = colour * 1.6});
  for (int j = 1; j < 15; j++) {
    const double t = j / 16.0;
    for (int i = -3 + j % 2; i <= 3; i += 2) {
      const double x = i * 0.26;
      const auto point = [&](double u) {
        const double height = 0.367 * u + 0.588 * u * (1 - u) - 0.31 * half(u) * x * x + 0.003;
        return base + axis * (r * u) + across * (x * half(u) * r) + side * (r * height);
      };
      const V3 start = point(t), forward = point(t + 1.0 / 16) - start;
      const V3 normal = (side + across * (0.62 * x)).normalized();
      const Colour tint = pink * (0.73 + 0.37 * t + 0.21 * cos(3 * i + j));
      draw.blade(start, normal, forward, 1, 0.136 * half(t) * r, 0, 0, tint,
                 {.panel = 1, .shape = 0.28, .fold = -0.054, .rows = 3, .cols = 2});
    }
  }
}

struct BellStem {
  const Recipe& p;
  double angle, spread, height, foot, reach;
  V3 dir = ray(angle), bend = ray(angle + PI / 2);

  V3 operator()(double t) const {
    V3 point = dir * (spread * (foot + reach * t));
    point += bend * (0.12 * p.variation * spread * sin(t * PI));
    if (p.variant == "windswept") point.x = point.x * (1 - 0.27 * t) + 0.19 * p.spread * t * t;
    point.y = height * t;
    point.x += p.lean * point.y;
    return point;
  }
};

struct Bells {
  const Recipe& p;
  FlowerRow s;
  Surfaces draw;
  Random& random;
  double stroke;
  bool crocus = s.form == "goblet", fritillary = s.form == "fritillary", harebell = s.form == "harebell";
  bool comfrey = s.form == "comfrey", forget = s.form == "forget";
  bool dry = p.variant == "dry", buds = p.variant == "buds";
  double fade = dry ? 0.91 : p.variant == "faded" ? 0.53 : 0;
  Colour leaf = Colour(p.leaf).lerp(Colour("#b99b59"), fade);
  Colour tips = Colour(p.tips).lerp(Colour("#eac9a9"), fade);
  double width = crocus ? 0.015 : comfrey ? 0.008 : harebell ? 0.0033 : 0.0046;

  double radius(int j) const { return max(stroke, width * (1 - j / 15.0)); }
  void calyx(const V3& base, const V3& axis, double r);
  void bell(const V3& base, const V3& axis, double r, const Colour& colour);
  void bloom(const V3& base, const V3& axis, double r, bool closed = false);
  void leaves(const BellStem& stem, int index);
  void nodding(const BellStem& stem, int index);
  void cymes(const BellStem& stem);
  void grow();
};

// The narrow calyx persists after the corolla falls. Bocking 14 is sterile.
void Bells::calyx(const V3& base, const V3& axis, double r) {
  const Frame around(axis);
  draw.bead(base, axis, 0.15 * r, 0.132 * r, leaf, 6, 3);
  for (int j = 0; j < s.count; j++) {
    const V3 side = around(j * 2 * PI / s.count);
    draw.blade(base, side, axis, (harebell ? 0.24 : 0.43) * r, (harebell ? 0.046 : 0.13) * r,
               (harebell ? 0.44 : 0.21) * r, 0.079 * r, leaf, {.rows = 4, .cols = 2});
  }
}

void Bells::bell(const V3& base, const V3& axis, double r, const Colour& colour) {
  const Frame around(axis);
  const double mouth = comfrey ? 0.26 : 0.476;
  const V3 shoulder = base + axis * (r * 0.26), end = base + axis * (r * 0.74);
  draw.tube(base, shoulder, 0.128 * r, 0.75 * mouth * r, colour, 15);
  draw.tube(shoulder, end, 0.75 * mouth * r, mouth * r, colour, 15);
  if (harebell) draw.tube(base, base + axis * (0.94 * r), 0.036 * r, 0.024 * r, s.core);
  BladeStyle style{.panel = 1, .fold = -0.39, .rows = 6};
  if (comfrey) style.tip_colour = s.core;
  for (int j = 0; j < s.count; j++) {
    const V3 side = around(j * 2 * PI / s.count);
    const V3 rim = end - axis * (0.145 * r) + side * (mouth * r * 0.86);
    draw.blade(rim, side, axis, r * (comfrey ? 0.29 : 0.425), mouth * r * 0.76, (comfrey ? 0.074 : 0.269) * r,
               -0.018 * r, colour, style);
  }
}

void Bells::bloom(const V3& base, const V3& axis, double r, bool closed) {
  Colour colour = tips * (1 + (random() - 0.5) * p.variation);
  const double opening = crocus ? 0.66 + random() * 0.46 : 0;
  const V3 centre = base + axis * (r * (dry ? 0.18 : 0.47));
  if (comfrey || harebell || (forget && (buds || closed || dry))) calyx(base, axis, r);
  const Frame around(axis);
  if (dry) {
    if (crocus || fritillary)
      draw.bead(base + axis * (0.28 * r), axis, 0.158 * r, 0.3 * r, leaf, 12, 6, "ribbed");
    if (harebell) draw.bead(centre, axis, 0.078 * r, 0.126 * r, leaf);
    if (forget)
      for (int j = 0; j < 4; j++)
        draw.bead(centre + around(j * PI / 2) * (0.096 * r), axis, 0.072 * r, 0.134 * r, Colour("#49372b"), 5, 3);
    return;
  }
  if (buds || closed) {
    if (forget || closed) colour = colour.lerp(Colour("#eb90b5"), 0.71);
    if (forget || comfrey) {
      const double length = (comfrey ? 0.33 : 0.207) * r;
      draw.bead(base + axis * length, axis, 0.185 * r, length, colour, 8, 5);
      return;
    }
    const double half_width = r * (crocus ? 0.113 : 0.197);
    for (int j = 0; j < s.count; j++)
      draw.blade(base, around(j * 2 * PI / s.count), axis, r * (0.87 + 0.039 * (j % 2)), half_width, 0.018 * r,
                 half_width, leaf.lerp(colour, 0.37),
                 {.panel = 1, .shape = 0.79, .fold = -0.38, .rows = 9, .tip_colour = colour});
    return;
  }
  if (comfrey || harebell) return bell(base, axis, r, colour);
  for (int j = 0; j < s.count; j++) {
    const V3 side = around(j * 2 * PI / s.count);
    if (crocus) {
      draw.blade(base, axis, side, opening * r, 0.367 * r, (j % 2 ? 1.02 : 0.86) * r, -0.16 * r, Colour("#e8c7fa"),
                 {.panel = 1, .shape = 0.86, .fold = 0.48, .flare = 0.24, .rows = 12, .tip_colour = colour});
      if (j % 2) {
        const V3 tip = centre + side * (r * 0.19);
        draw.tube(base, tip, r * 0.026, r * 0.022, s.core);
        draw.bead(tip, axis, r * 0.047, r * 0.22, Colour("#ffbe17"));
        draw.tube(centre, centre + axis * (0.49 * r) + side * (0.081 * r), 0.018 * r, 0.044 * r, s.core);
      }
    } else if (fritillary) {
      tepal(draw, base, axis, side, r * (j % 2 ? 1 : 0.95), colour);
      const V3 tip = centre + side * (r * 0.14);
      draw.tube(base, tip, 0.012 * r, 0.009 * r, s.core, 4);
      draw.bead(tip, axis, r * 0.033, r * 0.14, s.core);
    } else {
      draw.blade(base, axis, side, r, 0.393 * r, 0.15 * r, 0.044 * r, colour,
                 {.panel = 1, .shape = 0.48, .flare = 1.22});
      draw.blade(base, axis, side, 0.422 * r, 0.095 * r, 0.16 * r, 0.053 * r, Colour("#fffbe9"),
                 {.panel = 1, .rows = 4, .cols = 2});
    }
  }
  if (crocus) draw.tube(base, centre, 0.035 * r, 0.033 * r, s.core);
  if (forget) {
    draw.bead(base + axis * (r * 0.12), axis, 0.28 * r, 0.098 * r, s.core);
    draw.bead(base + axis * (r * 0.19), axis, 0.093 * r, 0.054 * r, Colour("#775122"));
  }
}

void Bells::leaves(const BellStem& stem, int index) {
  if (forget) {
    // The alternate leaves of fieldLeaves in plants/field-flowers.js, along this curved stem.
    for (int j = 0; j < 7; j++) {
      const double angle = index * turn + j * turn;
      const double length = s.blade_length * (0.84 + 0.3 * random()) * (1 - 0.045 * j);
      const Colour tint = leaf * (0.72 + 0.51 * random());
      draw.blade(stem(0.06 + j * 0.109), up, ray(angle), length, s.blade_width, length * 0.31, length * 0.23, tint,
                 {.shape = 0.75, .fold = 0.21, .ripple = 0.048, .phase = angle});
    }
    return;
  }
  for (int j = 0; j < (comfrey ? 10 : 6); j++) {
    const V3 side = ray(stem.angle + j * turn);
    const double t = crocus ? 0.018 : comfrey ? max(0.02, (j - 2) * 0.13) : 0.08 + j * 0.14;
    const double length = s.blade_length * (0.76 + 0.24 * random()) * (1 - t * 0.58);
    const Colour tint = leaf * (0.79 + 0.47 * random());
    if (crocus) {
      const double reach = length * (0.18 + 0.49 * random());
      draw.blade(stem(t), up, side, reach, s.blade_width, length, 0.07, tint, {.shape = 0.23});
      const Colour stripe(dry ? "#cbbb93" : "#ddedc6");
      draw.blade(stem(t), up, side, reach, 0.0022, length, 0.071, stripe, {.cols = 2});
    } else {
      if (harebell && j < 2)
        draw.blade(stem(0.016), up, side, 0.086, 0.035, 0.023, 0.018, tint, {.teeth = 6, .shape = 0.45});
      draw.blade(stem(t), up, side, length, s.blade_width * (1 - t * 0.67), length * (comfrey ? 0.17 : 0.71),
                 length * 0.27, tint, {.shape = comfrey ? 0.69 : 0.46, .flare = -0.36,
                                       .ripple = comfrey ? 0.16 : 0.035, .phase = stem.angle + j});
    }
  }
}

void Bells::nodding(const BellStem& stem, int index) {
  for (int k = 0; k < (harebell ? 2 + index % 2 : 1); k++) {
    const V3 root = stem(1 - k * 0.134), side = ray(stem.angle + k * turn);
    V3 last = root;
    for (int j = 1; j <= 7; j++) {
      const double t = j / 7.0;
      const V3 next = root + side * (0.095 * t) + up * (0.21 * t * (1 - t) + (k ? 0.083 * t : 0));
      draw.tube(last, next, radius(7), radius(7), leaf, 5);
      last = next;
    }
    const V3 axis = (side + up * (harebell ? -0.84 - random() : -5)).normalized();
    const double size = s.size * (0.89 + 0.11 * random());
    bloom(last, axis, size);
  }
}

// Both borage relatives carry a sequence of flowers along a curling cyme.
void Bells::cymes(const BellStem& stem) {
  for (int k = 0; k < 2; k++) {
    const V3 root = stem(1 - k * 0.126), side = ray(stem.angle + k * turn);
    V3 last = root;
    if (comfrey) draw.blade(root, up, side, 0.085, 0.019, 0.028, 0.034, leaf, {.ripple = 0.14});
    const int flowers = comfrey ? 9 : 8;
    for (int j = 0; j < flowers; j++) {
      const double t = double(j + 1) / flowers;
      const double reach = (comfrey ? 0.082 : 0.11) * sin(1.91 * t);
      const V3 joint = root + side * reach + up * (0.33 * t - 0.24 * t * t);
      draw.tube(last, joint, radius(7), radius(7), leaf, 5);
      last = joint;
      const V3 out = comfrey ? side.cross(up) * (j % 2 ? 1 : -1) : ray(stem.angle + j * turn);
      const V3 axis = (out + up * (comfrey ? -1.79 : 0.59 + random())).normalized();
      const V3 base = joint + axis * (s.size * (comfrey ? 0.7 : dry ? 1.65 : 1.12));
      draw.tube(joint, base, 0.0019, 0.0014, leaf, 4);
      bloom(base, axis, s.size * (1 - 0.24 * t), j >= flowers - 2);
    }
    draw.bead(last, up, radius(7), radius(7), leaf, 5, 3);
  }
}

void Bells::grow() {
  const double stature = dry && crocus ? 0.14 : dry && fritillary ? 0.9 : *s.stature;
  const double scale = p.variant == "sparse" ? 0.5 : p.variant == "peak" ? 1.4 : 1;
  const int count = p.density ? max(1, int(rounded(*s.stems * p.density * scale))) : 0;
  const double phase = random() * 2 * PI;
  const Colour stalk = crocus && !dry ? leaf.lerp(Colour("#fff7ea"), 0.75) : leaf;
  for (int i = 0; i < count; i++) {
    const double angle = phase + i * turn + random() * 0.24;
    const double spread = p.spread * sqrt((i + 0.24) / count);
    const double height = stature * (0.78 + 0.22 * random()) * (buds ? 0.81 : 1);
    const BellStem stem{p, angle, spread, height, crocus ? 0.31 : 0.15, crocus ? (dry ? 0.04 : 0.25) : 0.41};
    for (int j = 0; j < 7; j++)
      draw.tube(stem(j / 7.0), stem((j + 1) / 7.0), radius(j), radius(j + 1), stalk);
    leaves(stem, i);
    if (crocus) {
      const V3 axis = (up + stem.dir * (0.31 * random())).normalized();
      bloom(stem(1), axis, s.size);
    } else if (dry && fritillary) {
      // Fruiting fritillaries straighten to hold the capsule upright.
      const double size = s.size * (0.89 + 0.11 * random());
      bloom(stem(1), up, size);
    } else if (fritillary || harebell) nodding(stem, i);
    else cymes(stem);
  }
}

}  // namespace

void drawUkBells(const Recipe& p, const Row& s, Sink& sink, Random& random, bool) {
  // Keep stems about one texel wide on small cards so the bells stay attached.
  const double stroke = p.isCloseup() ? 0 : 1.14 * std::max(1.0, 2 * s.number("spread")) / p.resolution;
  Bells{p, FlowerRow(s), Surfaces(sink, p), random, stroke}.grow();
}

}  // namespace treegen
