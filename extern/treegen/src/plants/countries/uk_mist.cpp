// Blue sprays and pendant flowers. Ported from plants/countries/uk-mist.js.
#include "plants/directions.hpp"
#include "plants/flowers.hpp"
#include "plants/surfaces.hpp"
#include "table.hpp"

namespace treegen {
namespace {

using std::abs, std::cos, std::max, std::pow, std::sin, std::sqrt;

const Frame radial(up);

V3 at(const V3& point, double angle, double reach, double rise) {
  return point + radial(angle) * reach + up * rise;
}

// Project the downward direction onto the plane of the flower.
V3 lowerLip(const V3& axis) {
  return (-up - axis * (axis.dot(-up) / axis.lengthSq())).normalized();
}

struct Mist {
  const Recipe& p;
  const Row& s;
  Random& random;
  Surfaces draw;
  double stroke;

  const std::string_view form = s.text("form");
  const bool borage = form == "borage", honey = form == "honey", bugloss = form == "bugloss";
  const bool speedwell = form == "speedwell", barren = form == "barren";
  const bool heart_shaped = barren || bugloss;
  const bool buds = p.variant == "buds" || p.variant == "young", dry = p.variant == "dry";
  const double fade = dry ? 0.91 : p.variant == "faded" ? 0.49 : 0;
  const Colour leaf = Colour(p.leaf).lerp(Colour("#afa058"), fade);
  const Colour stalk = leaf.lerp(Colour(barren ? "#a54738" : "#bccb80"), 0.32);
  const Colour tips = Colour(p.tips).lerp(Colour("#eac6a3"), fade);
  const Colour core = Colour(s.text("core")).lerp(Colour("#925b35"), fade);
  const Colour cream{"#fffbed"}, guide_colour{"#391457"};
  const double blade_length = s.number("bladeLength"), blade_width = s.number("bladeWidth");
  const double size = s.number("size"), stature = s.number("stature");
  const int petals = int(s.number("count"));

  double vary(double range = 0.6) { return 1 + (random() - 0.5) * range * p.variation; }

  void stem(const V3& from, const V3& to, double radius, double tip) {
    draw.tube(from, to, max(radius, stroke), max(tip, stroke), stalk, 5);
  }
  void stem(const V3& from, const V3& to, double radius) { stem(from, to, radius, 0.8 * radius); }
  void arch(const V3& start, const V3& control, const V3& end, double radius);
  void heart(const V3& base, double a, double scale, double slope);
  void foliage(const V3& node, double a, double scale, double height);
  void pendant(const V3& base, const V3& axis, double r, const Colour& colour);
  void openFlower(const V3& base, const V3& axis, double r, const Colour& colour);
  void bloom(const V3& base, const V3& axis, double r, double t = 0);
  void cyme(const V3& root, double a);
  void raceme(const V3& root, double a, double rise);
  void shoot(double a, double spread, double height);
  void grow();
};

void Mist::arch(const V3& start, const V3& control, const V3& end, double radius) {
  V3 prev = start;
  for (int j = 1; j <= 6; ++j) {
    const double t = j / 6.0;
    const V3 next = start.lerp(control, t).lerp(control.lerp(end, t), t);
    stem(prev, next, radius, radius);
    if (borage && !stroke) {
      const Frame around((next - prev).normalized());
      for (int k = 0; k < 4; ++k) {
        const V3 base = prev.lerp(next, k / 4.0);
        const V3 tip = base + around(j + turn * k) * 0.005;
        draw.tube(base, tip, 0.00038, 0.00005, cream, 3);
      }
    }
    prev = next;
  }
}

// Radiating veins meet at the petiole. Tuck the two basal lobes back around it,
// shortening the midrib.
void Mist::heart(const V3& base, double a, double scale, double slope) {
  const double length = blade_length * scale, width = blade_width * scale;
  const V3 forward = radial(a), side = radial(a + PI / 2);
  const Colour tint = leaf * vary(0.94);
  const double tilt = 0.52 * (random() - 0.5);
  constexpr int steps = 70;
  Sink& sink = draw.sink();
  for (int j = 0; j <= 6; ++j) {
    const double t = (j + 0.01) / 6.01;
    for (int i = 0; i <= steps; ++i) {
      const double u = 2.0 * i / steps - 1;
      const double angle = 3.06 * u, lobe = cos(7 * PI * u);
      const double vein = pow(max(0.0, lobe), 16);
      const double tooth = i % 2 ? (barren ? 0.083 : bugloss ? 0.017 : 0.049) : 0;
      const double r = t * (1 - tooth) * (1 - 0.93 * pow(u, 12));
      const double x = width * r * sin(angle);
      const double z = length * r * cos(angle) * (1 - 0.87 * u * u);
      const double lift = slope * z + tilt * x + length * t * (0.49 - 0.63 * t + 0.042 * lobe);
      const V3 pos = base + forward * z + side * x + up * lift;
      Colour colour = tint * (0.72 + 0.32 * t + 0.09 * lobe + 0.065 * cos(i * 3 + j));
      colour = colour.lerp(stalk, vein * (0.56 - 0.42 * t));
      if (barren) colour = colour.lerp(stalk, 0.85 * pow(t, 5));
      sink.vertex(pos * p.height, up, 0.625 + 0.109 * t * sin(angle), 0.625 + 0.109 * t * cos(angle), colour);
      if (i && j) draw.stitch(sink.count - 1, steps);
    }
  }
}

void Mist::foliage(const V3& node, double a, double scale, double height) {
  if (heart_shaped) {
    const V3 joint = at(node, a, scale * blade_length * 0.71, height);
    arch(node, at(node, a, scale * 0.038, 0.8 * height), joint, 0.0045 * scale);
    const int sides = barren ? 1 : 0;
    for (int sign = -sides; sign <= sides; ++sign) {
      const double b = a + sign * 1.22;
      const V3 base = barren ? at(joint, b, sign ? 0.047 : 0.098, 0.032) : joint;
      if (barren) stem(joint, base, 0.003);
      const double slope = -0.17 + 0.87 * random();
      heart(base, b, scale * (sign ? 0.84 : 1), slope);
    }
    return;
  }
  const double length = blade_length * scale, width = blade_width * scale;
  const Colour tint = leaf * vary();
  const double shape = speedwell ? 0.59 : honey ? 0.38 : 0.75;
  const double flare = speedwell ? -1 : honey ? -0.38 : -0.24;
  const double rise = length * height;
  const double twist = 0.94 * (random() - 0.5);
  const double ripple = borage ? 0.135 : 0.041;
  const BladeStyle style{.serration = speedwell ? 0.174 : 0.0,
                         .shape = shape,
                         .flare = flare,
                         .ripple = ripple,
                         .rows = 16,
                         .cols = 6,
                         .phase = a,
                         .torsion = twist};
  draw.blade(node, up, radial(a), length, width, rise, length * 0.27, tint, style);
  draw.blade(node, up, radial(a), length, width * 0.029, rise, length * 0.276, stalk, {.rows = 16, .cols = 2});
  if (honey && !stroke) {
    // Match the blade's folded surface at the inner columns for the pale flecks.
    for (int j = 2; j <= 12; ++j) {
      const double t = j / 16.0, x = j % 2 ? 1.0 / 3 : -1.0 / 3;
      const double half = width * (0.022 + pow(sin(PI * t), shape) * (1 + flare * (t - 0.5)));
      const double lift = 0.18 * x * x + ripple * (sin(12 * t + a + 6 * x) + 0.41 * sin(27 * t + 13 * x)) * t;
      V3 spot = at(node, a, length * t, rise * t + 1.08 * length * t * (1 - t));
      spot += radial(a - PI / 2) * (half * x * cos(twist * t * t));
      spot.y += half * (lift + x * sin(twist * t * t));
      draw.bead(spot, up, 0.0018 * scale, 0.0011 * scale, cream, 5, 2);
    }
  }
}

void Mist::pendant(const V3& base, const V3& axis, double r, const Colour& colour) {
  const Frame around(axis);
  const V3 mouth = base + axis * (0.84 * r);
  const double width = 0.24 * r;
  const V3 waist = base + axis * (0.48 * r);
  draw.tube(base, waist, 0.16 * r, 1.13 * width, colour, 12);
  draw.tube(waist, mouth, 1.13 * width, width, colour, 12);
  draw.bead(waist, axis, width, 0.27 * r, colour * 0.45);
  for (int k = 0; k < 5; ++k) {
    const V3 side = around(2 * PI * k / 5);
    const V3 rim = mouth + side * width;
    draw.blade(rim, side, axis, 0.17 * r, 0.145 * r, -0.018 * r, 0.02 * r, colour,
                 {.panel = 1, .rows = 5, .tip_colour = colour * 1.7});
  }
}

void Mist::openFlower(const V3& base, const V3& axis, double r, const Colour& colour) {
  const V3 down = lowerLip(axis);
  const Colour throat = colour.lerp(cream, borage ? 0.12 : speedwell ? 0.09 : 0.022);
  const double shape = borage ? 1.16 : barren ? 0.64 : 0.45;
  const double height = barren ? 0.31 : borage ? -0.16 : 0.115;
  for (int k = 0; k < petals; ++k) {
    const V3 dir = down.turned(axis, 2 * PI * k / petals);
    const bool small = speedwell && !k;
    const double width = borage ? 0.32 : speedwell && !small ? 0.55 : 0.398;
    const BladeStyle style{.panel = 1,
                           .shape = shape,
                           .flare = borage ? -0.45 : 0.91,
                           .ripple = 0.048,
                           .phase = double(k),
                           .tip_colour = colour};
    draw.blade(base, axis, dir, small ? 0.76 * r : r, width * r, height * r, -0.049 * r, throat, style);
    if (borage || speedwell)
      draw.blade(base, axis, dir, 0.364 * r, 0.117 * r, height * 0.34 * r, -0.012 * r, cream,
                 {.panel = 1, .rows = 4, .cols = 2, .tip_colour = colour});
    if (borage || barren) {
      const V3 tip = base + axis * (r * (borage ? 0.65 : 0.44)) + dir * (0.036 * r);
      const V3 root = base + dir * (0.176 * r);
      draw.tube(root, tip, 0.096 * r, 0.038 * r, core, 5);
      if (barren) {
        draw.bead(tip, dir, 0.047 * r, 0.089 * r, core, 5, 3);
        const V3 spur = base + dir * (0.35 * r) + axis * (-0.29 * r);
        draw.tube(root, spur, 0.143 * r, 0.049 * r, colour);
      }
    } else if (speedwell) {
      draw.blade(base + axis * (0.012 * r), axis, dir, (small ? 0.52 : 0.78) * r, 0.022 * r,
                 0.068 * r, -0.029 * r, Colour("#333aaf"), {.panel = 1, .rows = 5, .cols = 2});
      if (k % 2) {
        const V3 tip = base + dir * (0.44 * r) + axis * (0.55 * r);
        draw.tube(base, tip, 0.028 * r, 0.022 * r, cream, 4);
        draw.bead(tip, dir, 0.059 * r, 0.093 * r, Colour("#684785"), 6, 3);
      }
    } else {
      const V3 scale = base + dir * (0.179 * r) + axis * (0.07 * r);
      draw.bead(scale, axis, 0.113 * r, 0.096 * r, core, 5, 3);
    }
  }
  if (!borage && !barren)
    draw.bead(base, axis, 0.132 * r, 0.127 * r, speedwell ? stalk : Colour("#333252"), 6, 3);
}

void Mist::bloom(const V3& base, const V3& axis, double r, double t) {
  const bool closed = buds || t > 0.8;
  // Slightly enlarge subpixel flowers on small cards.
  if (stroke) r = max(r, 2.05 * stroke);
  Colour colour = tips * vary();
  draw.bead(base - axis * (0.137 * r), axis, r * 0.207, r * 0.141, leaf, 6, 3);
  if (borage || dry) {
    const V3 down = lowerLip(axis);
    for (int j = 0; j < 5; ++j) {
      const V3 dir = down.turned(axis, (2 * j + 1) * PI / 5);
      const double length = (borage ? 0.91 : 0.47) * r;
      draw.blade(base - axis * (0.086 * r), axis, dir, closed ? 0.24 * r : length, 0.107 * r,
                 closed ? length : -0.22 * r, -0.085 * r, leaf, {.rows = 5, .cols = 2});
    }
  }
  if (dry) {
    if (borage || bugloss || form == "hound") {
      const Frame around(axis);
      for (int k = 0; k < 4; ++k)
        draw.bead(base + axis * (0.19 * r) + around(k * PI / 2) * (0.17 * r), axis,
                  0.122 * r, 0.21 * r, Colour("#72532e"), 5, 3);
    } else {
      draw.bead(base + axis * (0.23 * r), axis, 0.28 * r, (speedwell ? 0.16 : 0.42) * r, stalk, 7, 4, "ribbed");
    }
  } else if (closed) {
    const Colour tint = leaf.lerp(colour, buds ? 0.24 : 0.59);
    draw.bead(base + axis * (0.31 * r), axis, 0.257 * r, 0.42 * r, tint, 7, 4, "cone");
  } else if (honey) pendant(base, axis, r, colour);
  else openFlower(base, axis, r, colour);
}

// Alternate pedicels along the unfurling tip. Honeywort carries its bells beneath
// overlapping bracts, borage on longer, hooked stalks.
void Mist::cyme(const V3& root, double a) {
  V3 last = root;
  const int flowers = honey ? 6 : borage ? 7 : 10;
  for (int j = 0; j < flowers; ++j) {
    const double t = double(j + 1) / flowers;
    const double reach = (honey ? 0.108 : borage ? 0.091 : 0.068) * sin(2.13 * t);
    const V3 joint = at(root, a, reach, honey ? 0.137 * t - 0.19 * t * t : 0.319 * t - 0.222 * t * t);
    stem(last, joint, 0.0033 - 0.0016 * t);
    last = joint;
    const V3 dir = radial(a + (j % 2 ? 1 : -1) * (0.63 + random() * 1.45));
    const double rise = honey ? -2.35 : borage ? -0.38 - random() : 0.37 + 1.4 * random();
    const V3 axis = (dir + up * rise).normalized();
    if (honey) {
      const Colour tint = leaf.lerp(core, 0.4 + 0.54 * t);
      const V3 end = (radial(a) + dir * 0.67).normalized();
      draw.blade(joint, up, end, 0.062, 0.034, 0.064 - 0.117 * t, 0.021, tint,
                 {.shape = 0.49, .fold = 0.38, .flare = -0.48, .torsion = j % 2 ? 0.6 : -0.6, .tip_colour = core});
    }
    const double length = honey ? 0.024 : borage ? 0.046 : 0.02;
    const V3 base = joint + axis * (length * vary());
    if (borage) arch(joint, joint + dir * 0.031 + up * 0.038, base, 0.0022);
    else stem(joint, base, 0.0016);
    const double radius = size * (1.12 - 0.29 * t) * vary(0.32);
    bloom(base, axis, radius, t);
  }
}

void Mist::raceme(const V3& root, double a, double rise) {
  const int flowers = barren ? 7 : 8;
  V3 prev = root;
  for (int j = 0; j < flowers; ++j) {
    const double t = double(j) / (flowers - 1);
    const V3 joint = at(root, a, 0.137 * t * (0.56 + 0.44 * t), rise * t);
    if (j) stem(prev, joint, 0.0035 - 0.0018 * t);
    prev = joint;
    const double b = a + j * turn;
    const double reach = (barren ? 0.09 : 0.069) * (1 - 0.55 * t) * vary();
    const double lift = (barren ? -0.86 : 0.68) + 0.68 * (random() - 0.5);
    const V3 axis = (radial(b) + up * lift).normalized();
    const V3 base = at(joint, b, reach, reach * (barren ? -0.26 : 0.57));
    if (barren) arch(joint, at(joint, b, reach * 0.92, 0.049), base, 0.00175);
    else stem(joint, base, 0.0017);
    const double radius = size * vary(0.38) * (1 - 0.18 * t);
    bloom(base, axis, radius, t);
  }
}

void Mist::shoot(double a, double spread, double height) {
  const double bend = (random() - 0.5) * 0.24 * p.variation;
  const auto point = [&](double t) {
    const double sweep = speedwell ? 0.49 * (1 - pow(1 - t, 3)) : 0.39 * t;
    V3 pos = at({}, a, spread * (0.12 + sweep), height * (speedwell ? pow(t, 1.55) : t));
    pos += radial(a + PI / 2) * (bend * sin(PI * t));
    pos.x += p.lean * pos.y;
    if (p.variant == "windswept") pos.x += (0.21 * p.spread - 0.25 * pos.x) * t * t;
    return pos;
  };
  const double girth = borage || honey ? 0.008 : 0.0049;
  const auto radius = [girth](int j) { return girth * (1 - 0.051 * j); };
  for (int j = 0; j < 10; ++j) {
    const V3 node = point(j / 10.0);
    stem(node, point((j + 1) / 10.0), radius(j), radius(j + 1));
    const double b = a + j * (speedwell ? PI / 2 : turn);
    if (heart_shaped) {
      if (j < 2) {
        const double rise = (barren ? 0.26 : 0.17) + 0.24 * random();
        const double scale = vary();
        foliage(point(0), b, scale, rise);
      } else if (bugloss && (j == 3 || j == 6)) {
        foliage(node, b, 0.74 - 0.063 * j, 0.091);
      }
    } else if (j > 0) {
      const double scale = (1 - 0.046 * j) * vary(0.47);
      const double rise = 0.036 + 0.48 * random();
      foliage(node, b, scale, rise);
      if (speedwell) foliage(node, b + PI, scale, 0.26);
    }
  }
  if (speedwell) {
    for (int sign : {-1, 1}) raceme(point(0.9), a + sign * 1.37, height * 0.78);
  } else {
    for (int side : {0, -1, 1}) {
      const V3 joint = point(side ? 0.7 + 0.1 * side : 1);
      const double b = a + side * 1.49 * vary(0.55);
      const V3 root = side ? at(joint, b, p.spread * 0.28, (height - joint.y) * 0.78) : joint;
      if (side) {
        arch(joint, at(joint, b, p.spread * 0.24, 0.051), root, 0.0032);
        if (!barren) foliage(root, b + turn, bugloss ? 0.24 : 0.39, bugloss ? 0.039 : 0.38);
      }
      if (barren) raceme(root, b, 0.072);
      else cyme(root, b);
    }
  }
}

void Mist::grow() {
  const double density = p.density * (p.variant == "sparse" ? 0.5 : p.variant == "peak" ? 1.4 : 1);
  const int count = density ? max(1, int(rounded(s.number("stems") * density))) : 0;
  const double phase = random() * 2 * PI;
  for (int i = 0; i < count; ++i) {
    const double a = phase + i * turn + random() * 0.31;
    const double spread = p.spread * sqrt((i + 0.17) / count);
    const double height = stature * (i ? 0.7 + 0.29 * random() : 1) * (buds ? 0.79 : 1);
    shoot(a, spread, height);
  }
}

}  // namespace

void drawUkMist(const Recipe& p, const Row& s, Sink& sink, Random& random, bool is_picture) {
  // Keep pedicels one texel across in the rolling projection buffer, at true scale in the mesh.
  const double stroke = is_picture ? 1.12 * std::max(1.0, 2 * s.number("spread")) / p.resolution : 0;
  Mist{p, s, random, Surfaces(sink, p), stroke}.grow();
}

}  // namespace treegen
