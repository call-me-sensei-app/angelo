// Spring flowers of the Czech woodland floor. Ported from plants/countries/cz-woodland.js.
#include "plants/directions.hpp"
#include "plants/flowers.hpp"
#include "plants/surfaces.hpp"
#include "table.hpp"

namespace treegen {
namespace {

using std::abs, std::cos, std::max, std::pow, std::sin, std::sqrt;

// The flowers use frame(up), whose first direction points down the negative Z axis.
const Frame horizontal(up);

V3 at(const V3& base, double angle, double reach, double height) {
  return base + horizontal(angle) * reach + up * height;
}

struct Sample {
  V3 position;
  Colour colour;
};

class Woodland {
 public:
  Woodland(const Recipe& p, const Row& s, Sink& sink, Random& random, bool is_picture)
      : p_(p), random_(random), draw_(sink, p),
        anemone_(s.is("form", "yellowAnemone")), violet_(s.is("form", "earlyViolet")), paris_(s.is("form", "paris")),
        vinca_(s.is("form", "periwinkle")), lungwort_(s.is("form", "obscura")),
        pea_(s.is("form", "springPea")),
        buds_(p.variant == "buds"), dry_(p.variant == "dry"),
        count_(int(s.number("count"))), size_(s.number("size")),
        blade_length_(s.number("bladeLength")), blade_width_(s.number("bladeWidth")),
        phase_(random() * 2 * PI), wind_(p.variant == "windswept" ? p.spread * 0.202 : 0),
        // Keep a full pixel even across the narrow side of a five-sided stem on mobile.
        stroke_(is_picture ? 1.49 * max(1.0, 2 * s.number("spread")) / p.resolution : 0) {
    const double fade = dry_ ? 0.92 : p.variant == "faded" ? 0.47 : 0;
    leaf_ = Colour(p.leaf).lerp(Colour("#ba934e"), vinca_ ? 0.24 * fade : fade);
    stalk_ = leaf_.lerp(Colour("#c6d665"), 0.31);
    tips_ = Colour(p.tips).lerp(Colour("#e5ba95"), fade);
    core_ = Colour(s.text("core")).lerp(Colour("#a4754c"), fade);
  }

  void grow(const Row& s);

 private:
  const Recipe& p_;
  Random& random_;
  Surfaces draw_;
  const bool anemone_, violet_, paris_, vinca_, lungwort_, pea_;
  const bool buds_, dry_;
  const int count_;
  const double size_, blade_length_, blade_width_, phase_, wind_, stroke_;
  Colour leaf_, stalk_, tips_, core_;
  const Colour cream_{"#fffbe7"}, vein_colour_{"#89185e"};

  double vary() { return 1 + (random_() - 0.5) * p_.variation * 0.56; }

  void stem(const V3& from, const V3& to, double radius = 0.004) {
    draw_.tube(from, to, max(stroke_, radius), max(stroke_, 0.87 * radius), stalk_, 5);
  }

  // Stitch only adjacent rows so the sheets also fit the rolling atlas buffer.
  void sheet(int rows, int cols, int panel, const auto& sample) {
    Sink& sink = draw_.sink();
    for (int j = 0; j <= rows; j++) {
      for (int i = 0; i <= cols; i++) {
        const auto [position, colour] = sample(double(j) / rows, 2.0 * i / cols - 1, i);
        sink.vertex(position * p_.height, up, 0.518 + 0.25 * panel + 0.214 * i / cols, 0.518 + 0.214 * j / rows,
                    colour);
        if (j && i) draw_.stitch(sink.count - 1, uint32_t(cols));
      }
    }
  }

  void basalLeaf(const V3& node, double a, double reach, double h, double scale) {
    V3 joint = at(node, a, reach, h);
    V3 mid = at(node, a, reach * 0.36, h * 0.56);
    joint.x += h * (p_.lean + h * wind_);
    mid.x += h * (0.56 * p_.lean + 0.31 * h * wind_);
    stem(node, mid, 0.006);
    stem(mid, joint, 0.005);
    const double length = scale * blade_length_, width = scale * blade_width_;
    const Colour green = leaf_ * vary();
    const double tilt = (random_() - 0.5) * 0.71;
    // Radiate veins from the petiole into the two rear lobes and around the margin.
    sheet(5, 48, 0, [&](double t, double x, int i) {
      const double b = x * 3.01;
      const double vein = cos(8 * PI * x);
      const double radius = (0.004 + 0.996 * t) * (1 - 0.95 * pow(x, 12)) * (violet_ && i % 2 ? 0.947 : 1);
      const double z = length * radius * cos(b) * (1 - 0.76 * x * x);
      const double w = width * radius * sin(b) * (violet_ ? 0.68 + 0.68 * x * x : 1);
      const double slope = violet_ ? 0.43 : 0.33 * sin(a);
      V3 pos = at(joint, a, z, tilt * w + slope * z + length * t * (0.47 - 0.53 * t + 0.018 * vein));
      pos += horizontal(a + PI / 2) * w;
      const Colour colour = green * (0.77 + 0.28 * t + 0.07 * vein + 0.048 * sin(23 * b + t));
      return Sample{pos, colour.lerp(cream_, pow(max(0.0, vein), 8) * (0.115 - 0.096 * t))};
    });
  }

  // Anemone has a single whorl of cut bracts.
  void divided(const V3& node, double a, double scale) {
    const V3 joint = at(node, a, 0.022 * scale, 0.012);
    stem(node, joint, 0.005);
    for (int k : {-1, 0, 1}) {
      const double angle = a + k * 0.58;
      const double length = scale * blade_length_ * (k ? 0.81 : 1);
      const Colour green = leaf_ * vary();
      for (int j : {-1, 0, 1}) {
        const V3 dir = horizontal(angle + j * 0.265);
        draw_.blade(joint, up, dir, length * (j ? 0.77 : 1), scale * blade_width_ * (j ? 0.65 : 0.87),
                    length * (0.42 * sin(angle) + (j ? -0.03 : 0.12)), length * 0.16, green,
                    {.serration = 0.2, .shape = 0.83, .fold = 0.32,
                     .flare = 0.78, .rows = 10, .cols = 2});
      }
    }
  }

  void foliage(const auto& stemAt, double a) {
    const V3 root = stemAt(0);
    if (violet_) {
      for (int j = 0; j < 3; j++)
        basalLeaf(stemAt(j * 0.235), a + j * turn, 0.174 - j * 0.041, 0.23 - 0.062 * j, vary() * (1 - 0.16 * j));
    } else if (anemone_) {
      for (int j = 0; j < 3; j++) divided(stemAt(0.726), a + j * 2 * PI / 3, vary());
    } else if (paris_) {
      for (int j = 0; j < 4; j++) {
        const double b = a + j * PI / 2, length = blade_length_ * vary();
        const double slope = 0.23 * sin(b + phase_);
        const V3 node = stemAt(0.802);
        sheet(12, 12, 0, [&](double t, double x, int) {
          const double w = blade_width_ * (0.018 + pow(sin(PI * t), 0.79)) * x;
          const double rib = cos(6 * PI * x);
          V3 pos = at(node, b, length * t, length * t * (slope + 0.46 - 0.57 * t));
          pos += horizontal(b + PI / 2) * w;
          pos.y += 0.24 * abs(w) - 0.002 * rib * sin(PI * t);
          return Sample{pos, leaf_ * (0.84 + 0.24 * t + 0.14 * rib + 0.071 * sin(51 * t + x * 7))};
        });
      }
    } else if (pea_) {
      for (int j = 0; j < 4; j++) {
        const V3 node = stemAt(0.11 + 0.172 * j);
        const double b = a + j * 2.86;
        const double length = blade_length_ * vary() * (1 - 0.08 * j);
        const V3 end = at(node, b, length * 1.34, length * 0.82);
        stem(node, end);
        draw_.blade(node, up, horizontal(b + 1), 0.063, 0.017, 0.052, 0.014, leaf_);
        for (int k = 0; k < 3; k++) {
          const V3 pair = node.lerp(end, 0.26 + 0.35 * k);
          for (int sign : {-1, 1}) {
            const Colour green = leaf_ * vary();
            draw_.blade(pair, up, horizontal(b + sign * (1.24 - 0.34 * k)), length, blade_width_ * (1 - j * 0.087),
                        length * (0.11 + sin(b) * 0.27), length * 0.24, green,
                        {.shape = 0.88, .fold = 0.3, .flare = -0.35});
          }
        }
      }
    } else {
      for (int j = 0; j < 5; j++) {
        const V3 node = stemAt(0.138 + 0.166 * j);
        const double b = a + j * (vinca_ ? PI / 2 : turn);
        const double length = blade_length_ * vary() * (1 - j * (vinca_ ? 0.068 : 0.14));
        for (int k = 0; k < (vinca_ ? 2 : 1); k++) {
          const V3 dir = horizontal(b + k * PI);
          const V3 start = vinca_ ? node + dir * 0.024 : node;
          if (vinca_) stem(node, start);
          const Colour green = leaf_ * vary();
          draw_.blade(start, up, dir, length, blade_width_ * length / blade_length_,
                      length * (0.21 + 0.34 * sin(b + k * PI)), length * 0.186, green,
                      {.shape = 0.68, .fold = 0.31, .flare = vinca_ ? 0.04 : -0.78, .ripple = vinca_ ? 0.023 : 0.11,
                       .phase = b, .torsion = 0.48 * cos(b)});
        }
      }
    }
  }

  void bud(const V3& base, const V3& axis, double r, const Colour& colour) {
    draw_.bead(base + axis * (0.31 * r), axis, 0.246 * r, 0.35 * r, leaf_, 7, 4);
    draw_.bead(base + axis * (0.59 * r), axis, 0.223 * r, 0.39 * r, colour, 8, 5);
  }

  void parisFlower(const V3& base, const V3& axis, double r, const Colour& colour) {
    const Frame around(axis);
    draw_.bead(base + axis * (0.21 * r), axis, (dry_ ? 0.31 : 0.162) * r, 0.21 * r,
               dry_ ? Colour("#292442") : core_, 12, 7);
    for (int j = 0; j < 8; j++) {
      const V3 dir = around(j * PI / 4);
      const double width = max(r * (j % 2 ? 0.027 : 0.142), stroke_ * 0.51);
      draw_.blade(base, axis, dir, r, width, r * (j % 2 ? 0.23 : -0.28), 0.19 * r, j % 2 ? colour : leaf_,
                  {.flare = -0.55, .cols = 2});
      if (dry_) continue;
      const V3 tip = base + around((j + 0.33) * PI / 4) * (r * 0.48) + axis * (0.49 * r);
      const double wire = max(0.023 * r, stroke_ * 0.43);
      draw_.tube(base, tip, wire, wire, colour, 4);
      draw_.bead(tip, axis, wire + 0.021 * r, 0.151 * r, Colour("#f6cd43"), 5, 3);
      draw_.tube(tip, tip + axis * (0.38 * r), wire, 0.005 * r, colour, 3);
      if (j % 2)
        draw_.tube(base + axis * (0.375 * r), base + axis * (0.54 * r) + dir * (0.142 * r),
                   0.027 * r, 0.008 * r, core_, 4);
    }
  }

  // Skew each periwinkle lobe to one side of its radius.
  void petal(const V3& centre, const V3& axis, const V3& dir, double r, const Colour& colour) {
    const V3 side = dir.cross(axis);
    sheet(10, 8, 1, [&](double t, double x, int) {
      const double w = (0.035 + pow(sin(PI * t), 0.53) * (0.62 + 0.68 * t)) * x;
      const double reach = vinca_ ? 0.09 + 0.86 * t - 0.31 * w * t : t * 0.853;
      const double lift = vinca_ ? 0.33 * t - 0.21 * t * t + 0.18 * w * t : 0.88 * t - 0.31 * t * t + 0.15 * w * w;
      const double skew = vinca_ ? 0.407 * w + 0.41 * square(t) - 0.087 * w * w : 0.389 * w;
      const V3 pos = centre + dir * (reach * r) + axis * (lift * r) + side * (r * skew);
      Colour shade = colour * (0.79 + 0.31 * t);
      return Sample{pos, shade.lerp(core_, max(0.0, 1 - 3 * t))};
    });
  }

  void star(const V3& base, const V3& axis, double r, const Colour& colour) {
    const Frame around(axis);
    if (buds_) return bud(base, axis, r, colour);
    if (paris_) return parisFlower(base, axis, r, colour);
    if (dry_) {
      if (!vinca_) draw_.bead(base + axis * (0.196 * r), axis, 0.17 * r, 0.22 * r, stalk_, 9, 5, "ribbed");
      return;
    }
    const V3 centre = vinca_ ? base + axis * (0.7 * r) : base;
    if (vinca_) draw_.tube(base, centre, 0.116 * r, 0.188 * r, colour, 10);
    for (int j = 0; j < count_; j++) {
      const V3 dir = around(j * 2 * PI / count_);
      if (vinca_) {
        petal(centre, axis, dir, r, colour);
      } else {
        draw_.blade(base, axis, dir, r * (0.956 + 0.059 * sin(j)), r * (anemone_ ? 0.397 : 0.254),
                    r * (0.229 + 0.121 * (j % 2)), -0.083 * r, colour * 0.82,
                    {.panel = 1, .shape = anemone_ ? 0.56 : 0.62, .fold = 0.31, .flare = 0.57, .ripple = 0.079,
                     .phase = double(j), .torsion = 0.23 * sin(j * turn), .tip_colour = colour * 1.22});
      }
    }
    if (vinca_) {
      draw_.bead(centre, axis, 0.212 * r, 0.07 * r, core_, 10);
      draw_.bead(centre + axis * (0.064 * r), axis, 0.073 * r, 0.023 * r, Colour("#443378"));
      return;
    }
    draw_.bead(base + axis * (0.136 * r), axis, 0.137 * r, 0.153 * r, leaf_.lerp(cream_, 0.18));
    constexpr int stamens = 20;
    for (int j = 0; j < stamens; j++) {
      const V3 tip = base + around(j * turn) * (r * (0.18 + 0.113 * j / stamens))
                     + axis * (r * (0.38 + 0.053 * sin(j * 5)));
      draw_.tube(base, tip, r * 0.017, r * 0.012, core_, 3);
      draw_.bead(tip, axis, 0.038 * r, 0.055 * r, core_, 5, 3);
    }
  }

  void violetFlower(const V3& base, double a, double r, const Colour& colour) {
    const V3 dir = horizontal(a), axis = (dir + up * 0.24).normalized();
    const V3 side = horizontal(a + PI / 2), vertical = (up - dir * 0.24).normalized();
    if (dry_) return draw_.bead(base, up, r * 0.19, r * 0.38, leaf_, 8, 4, "ribbed");
    if (buds_) return bud(base, axis, r, colour);
    const Colour spur = colour * 0.36;
    const V3 end = base - dir * (0.58 * r) - up * (0.117 * r);
    draw_.tube(base, end, r * 0.126, r * 0.081, spur, 7);
    draw_.bead(end, dir, 0.083 * r, 0.098 * r, spur);
    for (double angle : {-1.91, 1.91, -0.54, 0.54, PI}) {
      const V3 petal = vertical * cos(angle) + side * sin(angle);
      const bool lower = angle == PI;
      draw_.blade(base, axis, petal, r * (lower ? 1.07 : 0.954), r * (lower ? 0.399 : 0.319),
                  0.18 * r, -0.105 * r, lower ? cream_ : colour,
                  {.panel = 1, .shape = 0.56, .fold = 0.306, .flare = 0.43, .torsion = 0.31 * sin(angle),
                   .tip_colour = colour * 1.28});
      if (cos(angle) > 0) continue;
      if (!lower)
        draw_.blade(base, axis, petal, 0.29 * r, 0.084 * r, 0.014 * r, -0.018 * r, cream_,
                    {.panel = 1, .cols = 2, .tip_colour = colour});
      const int pairs = lower ? 1 : 0;
      for (int sign = -pairs; sign <= pairs; sign++) {
        const V3 guide = petal + side * (sign * 0.26);
        draw_.blade(base, axis, guide, (lower ? 0.52 : 0.32) * r, 0.013 * r, 0.029 * r, -0.018 * r, spur,
                    {.panel = 1, .rows = 5, .cols = 2});
      }
    }
    draw_.bead(base + axis * (0.052 * r), axis, 0.091 * r, 0.133 * r, core_);
  }

  void cyme(const V3& node, double a) {
    V3 prev = node;
    for (int j = 0; j < 6; j++) {
      const double t = j / 5.0, b = a + (j % 2 ? 0.71 : -0.71);
      const V3 joint = at(node, a, 0.129 * t, 0.157 * t - 0.145 * t * t);
      if (j) stem(prev, joint);
      prev = joint;
      const V3 axis = (horizontal(b) + up * (1.23 - 1.96 * t)).normalized();
      const V3 base = joint + axis * 0.042;
      stem(joint, base, 0.003);
      const double r = size_ * (1 - 0.23 * t);
      const V3 rim = base + axis * (0.79 * r);
      const Colour colour = tips_.lerp(core_, pow(t, 1.5));
      draw_.tube(base, base + axis * (0.56 * r), 0.142 * r, 0.208 * r, leaf_, 6);
      if (dry_) continue;
      if (buds_ || j >= 4) {
        bud(base, axis, r, colour);
        continue;
      }
      draw_.tube(base + axis * (0.42 * r), rim, 0.15 * r, 0.27 * r, colour, 10);
      const Frame around(axis);
      for (int k = 0; k < 5; k++) {
        const V3 dir = around(k * 2 * PI / 5);
        draw_.blade(rim + dir * (0.13 * r), axis, dir, 0.43 * r, 0.241 * r, 0.134 * r, 0.059 * r, colour,
                    {.panel = 1, .shape = 0.52, .rows = 5, .cols = 3});
      }
      draw_.bead(rim - axis * (0.046 * r), axis, 0.176 * r, 0.06 * r, colour * 0.28, 6, 3);
    }
  }

  void raceme(const auto& stemAt, double a) {
    for (int j = 0; j < count_; j++) {
      const double t = double(j) / (count_ - 1), b = a + j * turn;
      const V3 node = stemAt(pea_ ? 0.788 + 0.212 * t : 0.735 + 0.265 * t);
      const V3 dir = horizontal(b), side = horizontal(b + PI / 2);
      const V3 base = at(node, b, 0.062 - 0.028 * t, 0.029 + 0.012 * t);
      stem(node, base, 0.0026);
      const double r = size_ * (1 - 0.22 * t);
      const V3 axis = (dir + up * -0.56).normalized();
      const Colour colour = pea_ ? tips_.lerp(core_, pow(1 - t, 1.5)) : tips_;
      if (dry_) {
        const V3 end = at(base, b, 0.047, pea_ ? -0.179 : -0.073);
        const Colour pod(pea_ ? "#463227" : "#988342");
        draw_.tube(base, end, 0.009, 0.005, pod, 5);
        continue;
      }
      if (buds_ || j == count_ - 1) {
        bud(base, axis, 0.69 * r, colour);
        continue;
      }
      const V3 keel = base + axis * (r * 0.55);
      draw_.bead(base, axis, 0.124 * r, 0.269 * r, leaf_, 6, 3);
      draw_.blade(
          base, up, dir, 0.579 * r, 0.419 * r, 0.582 * r, -0.206 * r, colour,
          {.panel = 1, .notch = 0.09, .shape = 0.47, .fold = -0.31, .flare = 1.06, .tip_colour = colour * 1.22});
      draw_.bead(keel, axis, 0.111 * r, 0.481 * r, core_ * 1.34);
      for (int sign : {-1, 1})
        draw_.blade(base, side, axis, 0.917 * r, 0.223 * r, sign * 0.134 * r, sign * 0.158 * r, colour,
                    {.panel = 1, .fold = -0.52 * sign, .flare = 0.54, .rows = 6, .tip_colour = core_});
    }
  }
};

void Woodland::grow(const Row& s) {
  const double density = p_.density * (p_.variant == "sparse" ? 0.5 : p_.variant == "peak" ? 1.4 : 1);
  const int stems = density ? max(1, int(rounded(s.number("stems") * density))) : 0;
  for (int i = 0; i < stems; i++) {
    const double a = phase_ + i * turn + 0.33 * random_();
    const double spread = p_.spread * sqrt((i + 0.24) / stems);
    const double height = s.number("stature") * (0.773 + 0.227 * random_()) * (buds_ ? 0.79 : 1);
    const V3 root = horizontal(a) * (spread * (paris_ ? 0.325 : 0.17));
    auto stemAt = [&](double t) {
      const double reach = spread * (paris_ ? 0.045 * t : vinca_ ? 0.49 * sin(1.86 * t)
                                                                : lungwort_ ? 0.298 * t : 0.437 * t);
      const double y = height * (vinca_ ? pow(t, 1.69) : t);
      V3 point = at(root, a, reach, y) + horizontal(a + PI / 2) * (spread * p_.variation * 0.139 * sin(PI * t));
      if (wind_) point.x *= 1 - 0.34 * t;
      point.x += p_.lean * y + wind_ * t * t;
      return point;
    };
    foliage(stemAt, a);
    const double radius = lungwort_ || paris_ ? 0.008 : 0.0058;
    for (int j = 0; j < 10; j++) stem(stemAt(j / 10.0), stemAt((j + 1) / 10.0), radius * (1 - j * 0.041));
    if (pea_) {
      raceme(stemAt, a);
    } else if (lungwort_) {
      cyme(stemAt(1), a);
      const V3 branch = at(stemAt(0.819), a + PI, 0.117, 0.104);
      stem(stemAt(0.819), branch, 0.005);
      cyme(branch, a + PI);
    } else if (violet_) {
      const double r = size_ * vary();
      const Colour colour = tips_ * vary();
      violetFlower(stemAt(1), a, r, colour);
    } else {
      for (int j = 0; j < (anemone_ && i % 2 ? 2 : 1); j++) {
        const V3 dir = horizontal(a + PI * j);
        const V3 base = j ? at(stemAt(0.726), a + PI, 0.159, 0.16) : stemAt(1);
        if (j) stem(stemAt(0.726), base);
        const double tilt = paris_ ? 0.17 : 0.59 + 0.91 * random_();
        const V3 axis = (up + dir * tilt).normalized();
        const double r = size_ * vary();
        const Colour colour = tips_ * vary();
        star(base, axis, r, colour);
      }
    }
  }
}

}  // namespace

void drawCzWoodland(const Recipe& p, const Row& s, Sink& sink, Random& random, bool is_picture) {
  Woodland(p, s, sink, random, is_picture).grow(s);
}

}  // namespace treegen
