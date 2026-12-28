// Flax and native shrubs of New Zealand. Lengths are metres on the whole plant; the brush then fits the result to the
// chosen height. Ported from nature/new-zealand-scrub.js.
#include "nature/forms.hpp"
#include "nature/parts.hpp"
#include "plants/surfaces.hpp"

namespace treegen {

using std::abs, std::cos, std::floor, std::max, std::min, std::pow, std::sin, std::sqrt;

namespace {

using Path = Brush::Path;
using Widths = std::initializer_list<double>;  // half widths of a leaf from the stalk to the tip

struct FoliageStyle {
  int cols = 2, tile = 1;
  double fold = 0.25, droop = 0.12, roll = 0;
  std::array<double, 2> light{0.72, 1.08};
  std::optional<Colour> tip{};  // the same as the base
};
// A leaf along `d`.
void addLeaf(Brush& b, const V3& root, const V3& d, double length, double half, const Colour& colour,
             const Widths& outline, const FoliageStyle& o = {}) {
  V3 side = d.cross(upward);
  if (side.lengthSq() < 1e-4) side = {1, 0, 0};
  side = side.normalized();
  if (o.roll != 0) side = side.turned(d, o.roll);
  const V3 face = side.cross(d).normalized();
  const Colour tip = o.tip.value_or(colour);
  b.patch(int(outline.size()) - 1, o.cols, o.tile, [&](double u, double t, int j, int) -> Brush::Dot {
    const double x = 2 * u - 1, w = half * outline.begin()[j];
    V3 place = root + d * (length * t) + side * (x * w) + face * (o.fold * w * abs(x));
    // Low leaves rest on the ground, so the canes stay rooted in it.
    place.y = max(0.004, place.y - o.droop * length * t * t);
    return {place, colour.lerp(tip, t) * ((o.light[0] + (o.light[1] - o.light[0]) * sqrt(t)) * (x != 0 ? 1 : 1.12))};
  });
}

// A tapered twig through a curved path.
void addTwig(Brush& b, const Path& path, double from, double to, const Colour& colour, int rows, int cols) {
  b.sweep(path, [=](double t) { return from + (to - from) * t; }, colour, {.rows = rows, .cols = cols});
}

Path curve(const V3& a, const V3& m, const V3& z) {
  return [=](double t) {
    const double s = 1 - t;
    return a * (s * s) + m * (2 * s * t) + z * (t * t);
  };
}
Path line(const V3& from, const V3& to) {
  return [=](double t) { return from.lerp(to, t); };
}
V3 axisAt(const Path& path, double t) { return (path(min(1.0, t + 0.02)) - path(max(0.0, t - 0.02))).normalized(); }
double azimuth(const V3& v) { return std::atan2(v.z, v.x); }

struct BushStyle {
  double height, wide;
  int canes, forks, shoots;
  double shoot, r;  // the usual length of a shoot, and the radius of a cane
  Colour bark;
  std::optional<Colour> green{};  // of the outer shoots: the bark
  double rough = 0.16, belly = 0.36, foot = 0.1, crook = 0, sag = 0.12;
  bool has_elbows = false;
};
struct Shoot {
  Path path;
  double length;
  V3 start, stop, d;
  int k;
  double deep;  // 0 in the heart, 1 outside
  double from, to;
  Colour bark;
  void draw(Brush& b) const { addTwig(b, path, from, to, bark, 3, 3); }
};

// A dense bush. Shoot tips are spread through the whole volume of an uneven mound, from the heart to the rim and down
// to the ground, and every one is joined to the nearest branch below it.
class Bush {
 public:
  Bush(Brush& b, const BushStyle& style) : b_(b), o_(style), middle_(style.height * style.belly) {}

  // Draws the wood. The shoots are left to the species.
  std::vector<Shoot> grow() {
    const int rows = o_.has_elbows ? elbows : 0;
    for (int i = 0; i < o_.canes; i++) {
      const V3 tip = spread(i, o_.canes * 1.35, 0.62 + 0.12 * b_.random(), 0);
      const V3 root = polar(azimuth(tip) + 0.5 * b_.random(), o_.foot * o_.wide * sqrt((i + 0.4) / o_.canes));
      const Path path = bent(root, tip, o_.has_elbows);
      const double girth = o_.r * (0.75 + 0.4 * b_.rng());
      addTwig(b_, path, girth, girth * 0.36, o_.bark, rows ? rows : 8, 6);
      mark(path, girth, 8, 0.12);
    }
    const int n = o_.canes * o_.forks;
    std::vector<std::pair<Path, double>> wood;
    for (int i = 0; i < n; i++) {
      const V3 tip = spread(i, n, 0.5 + 0.34 * b_.rng(), 1);
      const Joint& joint = nearest(tip, 0);
      const Path path = bent(joint.place, tip, o_.has_elbows);
      const double girth = min(joint.r * 0.8, o_.r * 0.5);
      addTwig(b_, path, girth, girth * 0.4, o_.bark, rows ? rows : 5, 4);
      wood.emplace_back(path, girth);
    }
    for (const auto& [path, girth] : wood) mark(path, girth, 6, 0.15);
    std::vector<Shoot> shoots;
    for (int i = 0; i < o_.shoots; i++) {
      const double layer = std::fmod(i * 0.7548776662 + 0.3, 1), deep = 0.3 + 0.7 * sqrt(layer);
      const V3 tip = spread(i, o_.shoots, deep * (1 + 0.07 * b_.random()), 2);
      const Joint& joint = nearest(tip, o_.shoot);
      const Path path = bent(joint.place, tip, false);
      shoots.push_back({path, max(tip.distanceTo(joint.place), 0.01), joint.place, tip, (tip - path(0.9)).normalized(),
                        i, layer, min(joint.r * 0.7, o_.r * 0.2), o_.r * 0.07,
                        (o_.bark * 0.8).lerp(o_.green.value_or(o_.bark), layer)});
    }
    return shoots;
  }

 private:
  static constexpr int elbows = 6;
  struct Joint {
    V3 place;
    double r;
  };

  V3 spread(int i, double n, double deep, double skew) const {
    // Two thirds of the tips fill the taller upper part.
    const double q = (i + 0.5) / n, y = q < 0.68 ? 1 - q / 0.68 : (0.68 - q) / 0.32;
    const double a = i * golden + b_.phase + skew;
    // Broad shoulders and hollows, so no two sides share an outline.
    const double swell = 1 + o_.rough * (0.6 * sin(2 * a + b_.phase + 1.7 * y) +
                                         0.55 * sin(3 * a - 2 * b_.phase - 2.4 * y) + 0.4 * sin(5 * a + 3 * y));
    const double k = swell * deep;
    return polar(a, o_.wide * pow(1 - y * y, 0.42) * k,
                 max(o_.height * 0.04, middle_ + (y > 0 ? o_.height - middle_ : middle_) * y * k));
  }
  void mark(const Path& path, double girth, int n, double from) {
    for (int j = 0; j <= n; j++) {
      const double t = from + (1 - from) * j / n;
      joints_.push_back({path(t), girth * (1 - 0.6 * t)});
    }
  }
  // The cheapest joint is about one shoot away and not above the tip.
  const Joint& nearest(const V3& tip, double ideal) const {
    return *std::ranges::min_element(joints_, {}, [&](const Joint& joint) {
      return abs(joint.place.distanceTo(tip) - ideal) + 0.9 * max(0.0, joint.place.y - tip.y);
    });
  }
  Path bent(const V3& from, const V3& to, bool has_elbows) {
    const double length = from.distanceTo(to), q = b_.random() * PI;
    const Frame ring((to - from).normalized());
    const Path arc = curve(from, from.lerp(to, 0.5) + upward * (-o_.sag * length) +
                                     ring(q) * (o_.crook * length * b_.random()), to);
    if (!has_elbows) return arc;
    // Sharp elbows at even steps; the sweep places one row on each.
    return [=, across = ring(q + 1)](double t) {
      const double x = t * elbows, k = floor(x), f = x - k;
      const auto side = [](double h) { return h <= 0 || h >= elbows ? 0 : std::fmod(h, 2) != 0 ? 1 : -1; };
      return arc(t) + across * (0.32 * (length / elbows) * (side(k) * (1 - f) + side(k + 1) * f));
    };
  }

  Brush& b_;
  const BushStyle o_;
  const double middle_;
  std::vector<Joint> joints_;
};

// New Zealand flax. Leaves stand in flat, two-ranked fans; every blade is folded into a keel at the base and opens out
// towards the point.
struct SwordStyle {
  Colour margin, sheath;
  double power, twist;
  int rows;
};
void addSword(Brush& b, const V3& root, double plane, int sign, double tilt, double bend, double length, double half,
              const Colour& colour, const SwordStyle& o) {
  constexpr std::array across{-1.0, -0.93, -0.5, 0.0, 0.5, 0.93, 1.0};
  const V3 out = polar(plane) * sign, over = polar(plane + PI / 2) * sign;
  const double step = length / o.rows;
  // Points are integrated once per row, then each row spreads across them.
  V3 middle = root, side, normal;
  double w = 0, open = 0;
  b.patch(o.rows, 6, 1, [&](double, double t, int j, int i) -> Brush::Dot {
    if (!i) {
      const double angle = tilt + bend * pow(t, o.power), roll = o.twist * t;
      if (j) {
        const double m = tilt + bend * pow(t - 0.5 / o.rows, o.power);
        middle += out * (step * sin(m));
        middle.y = max(0.012, middle.y + step * cos(m));
      }
      const V3 face = out * -cos(angle) + upward * sin(angle);
      side = over * cos(roll) + face * sin(roll);
      normal = face * cos(roll) + over * -sin(roll);
      w = half * (t < 0.62 ? 0.62 + 0.38 * sin(PI / 2 * (t / 0.62)) : max(0.015, 1 - pow((t - 0.62) / 0.38, 1.75)));
      // The two halves of the blade part from a tight fold to a shallow V.
      open = 1.38 - 1.12 * min(1.0, t * 1.9);
    }
    const double q = across[size_t(i)];
    Colour c = colour;
    if (t < 0.22) c = c.lerp(o.sheath, 0.75 * (1 - t / 0.22));
    if (t > 0.94) c = c.lerp(o.margin, 0.7);
    if (abs(q) == 1) c = c.lerp(o.margin, 0.85);
    return {middle + side * (q * w * cos(open)) + normal * (abs(q) * w * sin(open)),
            c * ((0.66 + 0.4 * sqrt(t)) * (i == 3 ? 1.14 : 1))};
  });
}

struct FlaxLook {
  bool is_large;
  Colour wood, bloomy, rust, straw, orange;
};

// Harakeke holds its pods upright. Those of mountain flax hang down and twist like a corkscrew.
void addFlaxPod(Brush& b, const V3& joint, const V3& tip, double s, bool is_large) {
  const double length = (is_large ? 0.075 : 0.13) * (0.8 + 0.4 * b.rng());
  const Colour black(is_large ? "#2a1c18" : "#3c2a1e");
  const Colour c = black.lerp(Colour("#8f9a45"), (is_large ? 0.1 : 0.35) * b.rng());
  if (is_large) {
    b.sweep(line(joint, joint + tip * length),
            [](double x) { return 0.0098 * pow(sin(PI * min(0.995, 0.12 + 0.88 * x)), 0.6); }, c,
            {.rows = 4, .cols = 6, .tile = 3, .sculpt = [](const V3& place, const V3& centre, double, double z) {
              return centre.lerp(place, 1 + 0.18 * cos(3 * z));
            }});
    return;
  }
  const double spin = tau * b.rng();
  const V3 out = polar(s + b.random());
  b.sweep([&](double x) {
    return joint + out * (0.05 * sin(1.7 * x) + 0.012 * sin(6 * x + spin)) +
           upward * (0.02 * sin(PI * x) - length * x);
  }, [](double x) { return 0.0088 * pow(sin(PI * min(0.995, 0.1 + 0.9 * x)), 0.55); }, c,
          {.rows = 7, .cols = 6, .tile = 3, .sculpt = [](const V3& place, const V3& centre, double x, double z) {
            return centre.lerp(place, 1 + 0.32 * cos(3 * z + 9 * x));
          }});
}

void addFlaxFlower(Brush& b, const V3& joint, const V3& tip, double s, bool is_young, const FlaxLook& o) {
  const bool is_large = o.is_large;
  const double length = (is_large ? 0.046 : 0.036) * (0.85 + 0.3 * b.rng());
  const V3 nod = (tip + polar(s) * 0.35).normalized();
  const V3 top = joint + tip * (length * 0.6) + nod * (length * (is_young ? 0.1 : 0.4));
  const Path flower = curve(joint, joint + tip * (length * 0.45), top);
  b.sweep(flower, [&](double x) {
    return (is_large ? 0.0082 : 0.0066) * (0.42 + 0.75 * sin(PI * (0.1 + 0.68 * x))) * (is_young ? 0.75 : 1);
  }, is_large ? b.accent : Colour("#8f9a45"),
          {.rows = 3, .cols = 6, .tile = 2, .paint = [&](double x, double, const Colour& c, const V3&) {
            return o.rust.lerp(c, is_large ? x : min(1.0, 0.25 + x)).lerp(o.orange, is_large ? 0.3 * pow(x, 4) : 0.1) *
                   (0.86 + 0.2 * x);
          }});
  if (is_young) return;
  // Recurved petal tips, then the long stamens with orange pollen.
  for (int h = 0; h < 3; h++) {
    const double a = s + h * 2.1;
    addLeaf(b, flower(0.94), (polar(a, 0.8) + tip * 0.6).normalized(), length * 0.26, 0.0034,
            is_large ? o.orange : Colour("#b7b84a"), {1, 0.8, 0.08},
            {.cols = 1, .tile = 2, .droop = 0.3, .light = {0.95, 1.1}});
    addLeaf(b, flower(0.9), (nod + polar(a + 1) * 0.24 + tip * 0.4).normalized(), length * 0.5, 0.0016,
            is_large ? o.rust : Colour("#a03c2a"), {0.6, 0.6, 1.5, 0.4},
            {.cols = 1, .tile = 2, .droop = 0, .roll = double(h), .light = {1, 1.15}, .tip = o.orange});
  }
}

void flax(Brush& b) {
  const bool is_large = b.form == "harakeke";
  const FlaxLook look{is_large, Colour(is_large ? "#3b2423" : "#4d3a35"), Colour(is_large ? "#5a3a3c" : "#6a5468"),
                      Colour(is_large ? "#8e2416" : "#c0622c"), Colour("#a98f5f"), Colour("#f0912f")};
  const Colour margin(is_large ? "#7e3517" : "#7d5a22"), sheath(is_large ? "#a08a5c" : "#a7a05c");
  const std::array greens{b.base, Colour(is_large ? "#58733a" : "#7f9b3c"), Colour(is_large ? "#7c8d57" : "#93a848"),
                          Colour(is_large ? "#6b8060" : "#668a35")};
  const double foot = is_large ? 0.5 : 0.28;
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + i * golden, q = sqrt((i + 0.25) / b.count);
    const V3 root = polar(a, foot * q);
    // Outer fans lean away from the middle of the clump.
    const double plane = a + (i % 3 ? 0.5 : 1.2) * b.random();
    const int n = is_large ? 9 : 8;
    for (int j = 0; j < n; j++) {
      const int sign = j % 2 ? 1 : -1;
      const double age = (j + 0.5) / n;
      const double spread = (is_large ? 0.07 + 0.66 * pow(age, 1.3) : 0.1 + 0.72 * pow(age, 1.2)) + 0.05 * b.random();
      const double tilt = spread + 0.34 * q * sign * cos(a - plane);
      const bool is_old = age > 0.8 && b.rng() < 0.3, is_broken = is_large && b.rng() < 0.18;
      const double bend = is_broken  ? 1.5 + 0.8 * b.rng()
                          : is_large ? 0.12 + 0.5 * age * b.rng()
                                     : 0.6 + 1.3 * age * (0.6 + 0.6 * b.rng());
      const double turned = plane + 0.14 * b.random();
      const double length = (is_large ? 2.25 : 1.2) * (1 - 0.28 * age * age) * (0.86 + 0.2 * b.rng());
      const double half = (is_large ? 0.047 : 0.029) * (0.85 + 0.25 * b.rng());
      const Colour tint = b.varied(is_old ? look.straw : greens[size_t(i + j) % 4], 0.35);
      addSword(b, root + polar(plane) * (sign * 0.02 * age), turned, sign, tilt, bend, length, half, tint,
               {.margin = margin, .sheath = sheath, .power = is_large ? 3 : 1.9,
                .twist = (is_large ? 0.5 : 0.7) * b.random(), .rows = is_large ? 11 : 10});
    }
  }
  const int stems = is_large ? 6 : 4, arms = is_large ? 15 : 11;
  const double r = is_large ? 0.017 : 0.0095, from = is_large ? 0.6 : 0.5;
  for (int i = 0; i < stems; i++) {
    const double a = b.phase + 0.8 + i * golden, q = (i + 0.3) / stems;
    const double tall = (is_large ? 3.7 : 1.75) * (1 - 0.24 * q), lean = is_large ? 0.16 + 0.42 * q : 0.35 + 0.5 * q;
    const auto path = [&](double t) { return polar(a, foot * 0.45 * q + lean * (0.35 * t + 0.65 * t * t), tall * t); };
    b.sweep(path, [&](double t) { return r * (1.1 - 0.78 * t); }, look.wood,
            {.rows = 10, .cols = 7, .paint = [&](double t, double, const Colour& c, const V3&) {
              return c.lerp(look.bloomy, 0.6 * t) * (0.85 + 0.2 * t);
            }});
    const bool has_pods = i % 2 == 1;
    const double face = a + 0.4 * b.random();
    for (int j = 0; j < arms; j++) {
      const double u = double(j) / (arms - 1);
      const V3 start = path(from + (1 - from) * u * 0.97);
      const double s = face + (j % 2 ? 1 : -1) * (1.15 + 0.4 * b.random()) + PI / 2;
      const double reach = (is_large ? 0.24 : 0.17) * (1 - 0.7 * u) * (0.85 + 0.3 * b.rng());
      const V3 end = start + polar(s, reach, reach * (is_large ? 0.42 : 0.2));
      const Path arm = curve(start, start.lerp(end, 0.55) + upward * (-0.12 * reach), end);
      addTwig(b, arm, r * 0.42 * (1 - 0.4 * u), r * 0.22, look.wood.lerp(look.bloomy, 0.4), 3, 5);
      // A dry papery bract sits below each arm.
      if (j % 2 == 0)
        addLeaf(b, start, polar(s, 1, 0.9).normalized(), is_large ? 0.09 : 0.05, is_large ? 0.014 : 0.008,
                look.wood.lerp(look.straw, 0.35), {0.6, 1, 0.7, 0.05}, {.cols = 1});
      const int n = has_pods ? (is_large ? 6 : 4) : is_large ? 9 : 7;
      for (int k = 0; k < n * (1 - 0.45 * u); k++) {
        const V3 seat = arm(0.25 + 0.75 * (k + 0.5) / n), tip = polar(s + 1.5 * b.random(), 0.55, 1).normalized();
        const V3 joint = seat + tip * (is_large ? 0.014 : 0.01);
        addTwig(b, line(seat, joint), 0.0022, 0.0022, look.wood, 1, 3);
        if (has_pods) addFlaxPod(b, joint, tip, s, is_large);
        else addFlaxFlower(b, joint, tip, s, u > 0.8 && k % 2, look);
      }
    }
    if (is_large && i < 5) b.bead(path(1), 0.011, 0.05, look.wood.lerp(b.accent, 0.25), {.rows = 4, .cols = 6});
  }
}

// Opposite leaves in crossed pairs along the end of a shoot, older ones spreading wider. Leaves in the shaded heart are
// cut from fewer facets.
struct PairStyle {
  double step, reach, length, half;
  std::array<Colour, 3> tints;
  double droop;
  Colour young;
};
void addPairs(Brush& b, const Shoot& e, const PairStyle& o, const Widths& outline, const Widths& plain) {
  const bool is_inner = e.deep < 0.42;
  const double span = min(e.length * 0.94, o.reach);
  const int nodes = int(max(2.0, rounded(span / o.step)));
  for (int j = 0; j < nodes; j++) {
    const double t = 1 - span * (1 - (j + 0.7) / nodes) / e.length;
    const V3 place = e.path(min(1.0, t)), axis = axisAt(e.path, t);
    const Frame ring(axis);
    const bool is_last = j > nodes - 2;
    const double open = 1.3 - 0.85 * pow((j + 0.5) / nodes, 1.8), size = (is_last ? 0.7 : 1) * (0.84 + 0.3 * b.rng());
    for (int s = 0; s < 2; s++) {
      const V3 out = ring(e.k + j * PI / 2 + s * PI + 0.25 * b.random());
      // Lift the leaf faces to the light instead of leaving them on edge.
      const V3 d = ((out * sin(open) + axis * cos(open)).normalized() + upward * 0.14).normalized();
      Colour c = b.varied(o.tints[size_t(j + s + e.k) % 3], 0.4) * (is_inner ? 0.78 : 1);
      if (is_last) c = c.lerp(o.young, 0.45);
      addLeaf(b, place, d, o.length * size, o.half * size, c, is_inner ? plain : outline,
              {.cols = is_inner ? 1 : 2, .fold = 0.3, .droop = o.droop * (0.6 + 0.8 * b.rng())});
    }
  }
}

// The small open cup of a hebe flower: four lobes on a short tube.
void addCup(Brush& b, const V3& at, const V3& d, double length, double r, const Colour& colour, const Colour& inner) {
  const Frame ring(d);
  b.patch(1, 4, 2, [&](double u, double t) -> Brush::Dot {
    return {at + d * (length * t) + ring(u * tau) * (r * (t > 0 ? 1 : 0.2)), t > 0 ? colour : inner};
  }, true);
}

// A hebe spike: a tapering core of buds, clothed in open flowers whose long stamens stand well clear of them.
struct SpikeStyle {
  double r;
  int florets;
  double from, open;
  Colour petal, inner, bud, thread, anther;
  double lobe;
};
void addSpike(Brush& b, const Path& path, const SpikeStyle& o) {
  const auto along = [&](double u) { return o.from + (1 - o.from) * u; };
  const auto wide = [&](double u) { return o.r * (1 - 0.78 * pow(u, 1.5)); };
  b.sweep([&](double t) { return path(along(t)); },
          [&](double t) { return t > 0 ? wide(t) * (t > 0.99 ? 0.1 : 0.62) : o.r * 0.2; }, o.petal,
          {.rows = 5, .cols = 5, .tile = 2, .paint = [&](double t, double, const Colour& c, const V3&) {
            return c.lerp(o.bud, clamp((t - o.open + 0.12) * 5)) * (0.8 + 0.1 * t);
          }});
  for (int j = 0; j < o.florets; j++) {
    const double u = (j + 0.4) / o.florets, w = wide(u);
    const V3 at = path(along(u)), axis = axisAt(path, along(u));
    const V3 d = (Frame(axis)(j * golden) + axis * (0.15 + 0.75 * u * u)).normalized();
    if (u > o.open + 0.08 * b.random()) {
      addCup(b, at, d, w * 0.95, o.lobe * 0.5, o.bud, o.bud);
      continue;
    }
    addCup(b, at + d * (w * 0.25), d, w * 0.5, o.lobe * (0.85 + 0.3 * b.rng()), o.petal, o.inner);
    for (int h = 0; h < 1 + j % 2; h++) {
      const V3 lean = d + axis * (0.5 * b.random()), out = (lean + upward * (0.3 * b.random())).normalized();
      addLeaf(b, at + d * (w * 0.5), out, w * (0.8 + 0.4 * b.rng()), 0.0009, o.thread, {0.8, 1.5},
              {.cols = 1, .tile = 2, .droop = 0, .roll = double(j + h), .light = {1, 1.05}, .tip = o.anther});
    }
  }
}

void hebe(Brush& b) {
  const bool is_willow = b.form == "koromiko";
  const auto shoots = Bush(b, is_willow ? BushStyle{.height = 1.6, .wide = 0.78, .canes = 10, .forks = 5,
                                                    .shoots = 340, .shoot = 0.17, .r = 0.013,
                                                    .bark = Colour("#6d5a46"), .green = Colour("#8f9a52"),
                                                    .rough = 0.11, .crook = 0.25}
                                        : BushStyle{.height = 0.92, .wide = 0.62, .canes = 9, .forks = 5,
                                                    .shoots = 265, .shoot = 0.1, .r = 0.012,
                                                    .bark = Colour("#6d5a48"), .green = Colour("#80743f"),
                                                    .rough = 0.12, .belly = 0.34, .crook = 0.25}).grow();
  const Colour white = Colour("#fbfff4") * 1.5;
  const SpikeStyle spike =
      is_willow ? SpikeStyle{0.0195, 56, 0.2, 0.8, white, white * 0.92, Colour("#eef3dc"), white, white, 0.0066}
                : SpikeStyle{0.0185, 60, 0.2, 0.56, b.accent, b.accent * 0.8, Colour("#a3174f"), Colour("#c552b4"),
                             Colour("#5c2a78"), 0.0058};
  const PairStyle pairs =
      is_willow ? PairStyle{0.03, 0.17, 0.115, 0.0125, {b.base, Colour("#4f7d38"), Colour("#6d9348")}, 0.3,
                            Colour("#a3b866")}
                : PairStyle{0.02, 0.1, 0.082, 0.0185, {b.base, Colour("#3f7434"), Colour("#5b8a42")}, 0.08,
                            Colour("#8fa54c")};
  int gap = 0;
  for (const Shoot& e : shoots) {
    e.draw(b);
    if (is_willow) addPairs(b, e, pairs, {0.22, 0.94, 0.78, 0.04}, {0.25, 1, 0.06});
    else addPairs(b, e, pairs, {0.14, 0.72, 1, 0.9, 0.24}, {0.3, 1, 0.3});
    // Spikes rise from the leaf axils at the tips of the outer shoots.
    if (e.deep < 0.55 || e.stop.y < (is_willow ? 0.55 : 0.3) || ++gap % (is_willow ? 3 : 2)) continue;
    // The number is drawn anew before every round, also before the one that does not take place.
    for (int s = 0; s < (b.rng() < 0.35 ? 2 : 1); s++) {
      const V3 root = e.path(0.96), out = Frame(e.d)(e.k + s * PI + 0.4);
      const double length = (is_willow ? 0.165 : 0.082) * (0.85 + 0.3 * b.rng());
      const V3 d = (polar(azimuth(e.stop), 0.5, is_willow ? 0.8 : 0.9) + out * 0.45).normalized();
      const Path path = curve(root, root + d * (0.55 * length),
                              root + d * length + upward * (is_willow ? -0.16 * length : 0));
      addTwig(b, path, 0.0019, 0.0008, Colour("#a9b66a"), 3, 3);
      addSpike(b, path, spike);
    }
  }
}

// Whipcord hebe. The leaves are scales pressed to the stem, so each shoot is one plump cord; the scale pattern comes
// from the fruit tile.
void whipcord(Brush& b) {
  const auto shoots = Bush(b, {.height = 0.27, .wide = 0.22, .canes = 12, .forks = 5, .shoots = 400, .shoot = 0.06,
                               .r = 0.0042, .bark = Colour("#6a5442"), .rough = 0.12, .belly = 0.3, .foot = 0.2,
                               .crook = 0.3, .sag = 0.2}).grow();
  const std::array tints{b.base, Colour("#8a9430"), Colour("#a5a53a"), Colour("#6f8530")};
  const Colour white("#fdfcf8"), throat("#e9ecc9");
  const auto addCord = [&](const Path& path, double r, const Colour& colour, int rows) {
    b.sweep(path, [&](double t) { return r * (t > 0.99 ? 0.12 : 1); }, colour,
            {.rows = rows, .cols = 6, .tile = 3,
             .sculpt = [&](const V3& place, const V3& centre, double t, double a) {
               return centre.lerp(place, 1 + 0.1 * cos(2 * a + PI * rounded(t * rows)));
             },
             .paint = [](double t, double, const Colour& c, const V3&) { return c * (0.72 + 0.4 * t); }});
  };
  int heads = 0;
  for (const Shoot& e : shoots) {
    constexpr double r = 0.0027;
    const int i = e.k;
    const Colour c = b.varied(tints[size_t(i % 4)], 0.35) * (e.deep < 0.35 ? 0.8 : 1);
    const double from = max(0.0, 1 - 0.07 / e.length);
    if (from > 0) e.draw(b);
    addCord([&](double t) { return e.path(from + (1 - from) * (1 - pow(1 - t, 2.4))); }, r, c, 5);
    // Short side cords rise beside the main one, like the fingers of a hand.
    for (int j = 0; j < 2; j++) {
      const double t = max(0.05, 1 - (0.05 - 0.02 * j) / max(0.06, e.length));
      const V3 at = e.path(t), axis = axisAt(e.path, t), out = Frame(axis)(i + j * PI + 0.6 * b.random());
      const double length = 0.045 * (0.7 + 0.5 * b.rng());
      V3 bend = at + out * (0.34 * length) + axis * (0.3 * length);
      V3 end = at + out * (0.44 * length) + axis * length + upward * (0.2 * length);
      bend.y = max(0.006, bend.y);
      end.y = max(0.006, end.y);
      const Path arm = curve(at, bend, end);
      addCord([&](double s) { return arm(1 - pow(1 - s, 2.2)); }, r * 0.94,
              b.varied(tints[size_t(i + j + 1) % 4], 0.35), 4);
    }
    if (e.deep < 0.7 || e.stop.y < 0.1 || ++heads % 3) continue;
    // A tight head of small white flowers caps some of the cords.
    const V3 top = e.path(1);
    const Frame ring(e.d);
    for (int j = 0; j < 7; j++) {
      const double q = sqrt((j + 0.3) / 7);
      const V3 out = ring(j * golden), d = (upward + e.d + out * (1.5 * q)).normalized();
      const V3 at = top + d * 0.0035 + out * (0.004 * q);
      addCup(b, at, d, 0.0045, 0.002, throat, throat);
      const Frame face(d);
      for (int h = 0; h < 4; h++)
        addLeaf(b, at + d * 0.0035, (face(h * PI / 2 + j) + d * 0.45).normalized(), 0.0052, 0.0023, white,
                {0.5, 1, 0.45}, {.cols = 1, .tile = 2, .droop = 0, .light = {0.94, 1.06}});
    }
  }
}

// Kākābeak. Ferny leaves on arching branches, and hanging bunches of flowers. The keel is one long claw that bulges
// outwards and hooks to a point; the standard is swept back above it, and both leave the same small green calyx.
void addBeak(Brush& b, const V3& seat, const V3& out, double s, const Colour& red, const Colour& calyx) {
  const Colour pale("#f2a097"), dark("#a01528");
  const V3 across = polar(azimuth(out) + PI / 2);
  b.bead(seat, 0.0052, 0.0058, calyx, {.rows = 2, .cols = 5});
  const V3 bulge = seat + out * (0.62 * s) + upward * (-0.16 * s), hook = seat + out * (0.5 * s) + upward * (-0.78 * s);
  const Path upper = curve(seat, bulge, hook);
  const Path lower = curve(bulge, hook, seat + out * (0.12 * s) + upward * (-1.05 * s));
  b.sweep([&](double t) { return upper(t).lerp(lower(t), t); },
          [&](double t) { return s * (t > 0.99 ? 0.004 : 0.02 + 0.125 * pow(sin(PI * pow(t, 0.72)), 0.85)); }, red,
          {.rows = 8, .cols = 6, .tile = 2,
           .sculpt = [&](const V3& place, const V3& centre, double, double) {
             return place + across * (-0.42 * (place - centre).dot(across));
           },
           .paint = [&](double t, double, const Colour& c, const V3&) {
             return pale.lerp(c, min(1.0, 0.45 + 2.4 * t)).lerp(dark, 0.35 * t * t) * (0.94 + 0.1 * t);
           }});
  // The banner curls up and away from the claw to a point of its own.
  constexpr std::array half{0.3, 0.9, 1.0, 0.62, 0.03};
  const Path banner = curve(seat, seat + upward * (0.42 * s) + out * (0.1 * s),
                            seat + upward * (0.72 * s) + out * (-0.5 * s));
  b.patch(4, 2, 2, [&](double u, double t, int j, int) -> Brush::Dot {
    const double x = 2 * u - 1, w = half[size_t(j)] * 0.17 * s;
    return {banner(t) + across * (x * w) + out * (0.5 * w * abs(x)),
            (j < 2 ? red.lerp(pale, 0.4) : red).lerp(dark, 0.2 * t) * (x != 0 ? 0.98 : 1.06)};
  });
  for (const int q : {-1, 1})
    addLeaf(b, seat + across * (0.004 * q), (out + upward * -0.75 + across * (0.55 * q)).normalized(), 0.42 * s,
            0.06 * s, red * 0.9, {0.5, 1, 0.1}, {.cols = 1, .tile = 2, .droop = 0.15, .light = {0.95, 1.05}});
}

// Rounded oblong leaflets in pairs with one at the tip.
void addPinnateLeaf(Brush& b, const V3& root, const V3& d, double length, int n, const Colour& colour, double size) {
  V3 flat = d.cross(upward);
  if (flat.lengthSq() < 1e-4) flat = {1, 0, 0};
  flat = flat.normalized().turned(d, 0.5 * b.random());
  const double droop = 0.15 + 0.35 * b.rng();
  const auto path = [&](double t) { return root + d * (length * t) + upward * (-droop * length * t * t); };
  addLeaf(b, root, d, length, 0.0011, Colour("#8a9a58"), {1, 0.8, 0.4}, {.cols = 1, .tile = 0, .droop = droop});
  const V3 axis = axisAt(path, 0.6);
  const Colour light = b.varied(colour, 0.35);
  const auto addLeaflet = [&](int j, int s) {
    const double t = 0.14 + 0.86 * j / n, reach = size * (0.72 + 0.4 * sin(PI * (0.12 + 0.72 * t)));
    const V3 out = ((s ? flat * s + axis * 0.3 : axis) + upward * 0.1).normalized();
    addLeaf(b, path(t), out, reach, reach * 0.26, light, {0.62, 1, 0.64},
            {.cols = 1, .droop = 0.1, .roll = s * 0.12, .light = {0.9, 1.1}});
  };
  for (int j = 0; j < n; j++)
    for (const int s : {-1, 1}) addLeaflet(j, s);
  addLeaflet(n, 0);
}

void kakabeak(Brush& b) {
  const auto shoots = Bush(b, {.height = 1.22, .wide = 0.68, .canes = 9, .forks = 5, .shoots = 266, .shoot = 0.15,
                               .r = 0.0115, .bark = Colour("#75623f"), .green = Colour("#7f9a4a"), .rough = 0.12,
                               .belly = 0.38, .crook = 0.2}).grow();
  const std::array tints{b.base, Colour("#4d8a35"), Colour("#74ab48")};
  const Colour calyx("#9fb45c");
  std::vector<V3> taken;
  for (const Shoot& e : shoots) {
    e.draw(b);
    const bool is_inner = e.deep < 0.4;
    const int n = is_inner ? 2 : 3;
    const double span = min(0.9 * e.length, 0.14);
    for (int j = 0; j < n; j++) {
      const double t = 1 - span * (n - 0.9 - j) / n / e.length;
      const V3 axis = axisAt(e.path, t);
      const V3 d = (Frame(axis)(e.k + j * 2.6) + axis * (0.5 + 0.5 * (double(j) / n)) + upward * 0.12).normalized();
      addPinnateLeaf(b, e.path(min(1.0, t)), d, 0.155 * (0.85 + 0.35 * b.rng()), is_inner ? 6 : 8,
                     tints[size_t(e.k + j) % 3] * (is_inner ? 0.8 : 1), is_inner ? 0.041 : 0.035);
    }
    // Bunches hang clear of the leaves on the outer side, well apart.
    if (e.deep < 0.6 || e.stop.y < 0.36 || std::hypot(e.stop.x, e.stop.z) < 0.3 || taken.size() > 17 ||
        std::ranges::any_of(taken, [&](const V3& other) { return other.distanceTo(e.stop) < 0.24; }))
      continue;
    taken.push_back(e.stop);
    const double a = azimuth(e.stop);
    const V3 root = e.path(0.92), hub = root + polar(a, 0.1, -0.075);
    addTwig(b, curve(root, root + polar(a, 0.085, 0.012), hub), 0.0022, 0.0018, calyx, 4, 4);
    const int count = 6 + int(4 * b.rng());
    for (int j = 0; j < count; j++) {
      // Two whorls, the lower one tucked inside the upper.
      const int low = j % 2;
      const double s = a + j * tau / count + 0.45 * b.random(), reach = (low ? 0.018 : 0.036) * (0.8 + 0.5 * b.rng());
      const V3 from = hub + upward * (0.014 - 0.03 * low);
      const V3 seat = from + polar(s, reach, -0.012 - 0.03 * low - 0.022 * b.rng());
      addTwig(b, line(from, seat), 0.0012, 0.0012, calyx, 1, 3);
      const double size = 0.07 * (0.8 + 0.36 * b.rng());
      addBeak(b, seat, polar(s), size, b.varied(b.accent, 0.2), calyx);
    }
  }
}

// Matagouri: a dense tangle of thin dark twigs. Spines stand in opposite pairs, each pair at right angles to the last,
// with tiny leaves in the axils.
void matagouri(Brush& b) {
  const Colour grey("#7d766b"), dark("#51463c"), pale("#9d9587"), point("#5f3626"), white("#f6f5ea");
  const auto shoots = Bush(b, {.height = 1.12, .wide = 0.64, .canes = 11, .forks = 7, .shoots = 470, .shoot = 0.22,
                               .r = 0.0125, .bark = grey, .rough = 0.13, .foot = 0.16, .crook = 0.8, .sag = 0.05})
                          .grow();
  const std::array tints{b.base, Colour("#5d7436"), Colour("#7d8a3f")};
  for (const Shoot& e : shoots) {
    const int i = e.k;
    const Colour wood = i % 4 ? dark.lerp(grey, b.rng()) : dark.lerp(b.base, 0.35);
    addTwig(b, e.path, 0.0031, 0.0011, wood, 4, 3);
    const double span = min(e.length, 0.26);
    const int nodes = int(max(3.0, rounded(span / 0.043)));
    for (int j = 0; j < nodes; j++) {
      const double t = 1 - span * (1 - (j + 0.7) / nodes) / e.length;
      const V3 at = e.path(t), axis = axisAt(e.path, t);
      const Frame ring(axis);
      for (int s = 0; s < 2; s++) {
        const V3 out = ring(e.k + j * PI / 2 + s * PI + 0.15 * b.random());
        const V3 d = (out + axis * (0.38 + 0.2 * b.random())).normalized();
        const double length = 0.042 * (0.7 + 0.6 * b.rng());
        b.stem(at, at + d * length, 0.0016, 0.0002, wood.lerp(pale, 0.35),
               {.cols = 3, .paint = [&](double x, double, const Colour& c, const V3&) {
                 return c.lerp(point, 0.75 * x) * 0.95;
               }});
        const V3 g =
            (ring(e.k + j * 1.57 + s * PI + 0.9 * b.random()) + axis * 0.8 + upward * 0.3).normalized();
        for (int h = 0; h < (e.deep > 0.6 ? 2 : 1); h++)
          addLeaf(b, at, h ? (g + out * 0.9).normalized() : g, 0.019 * (0.7 + 0.6 * b.rng()), 0.0044,
                  tints[size_t(i + j + h) % 3], {0.45, 1, 0.45}, {.cols = 1, .droop = 0, .light = {0.85, 1.12}});
      }
      if (i % 6 || j % 2 == 0) continue;
      for (int h = 0; h < 3; h++) {
        const V3 d = (ring(h * 2.1 + j) + upward * 0.3).normalized();
        addCup(b, at + d * 0.002, d, 0.005, 0.0036, white, b.accent);
      }
    }
  }
}

// Wire-netting bush: dark wiry twigs that turn at every node and lace through each other. The small spoon leaves are
// thin enough to leave the wires bare.
void netting(Brush& b) {
  const Colour wood("#3b312b"), grey("#6f655b"), bronze("#a8812f"), berry("#b3201c"), silver("#a9ad92");
  const auto shoots = Bush(b, {.height = 0.98, .wide = 0.62, .canes = 10, .forks = 6, .shoots = 270, .shoot = 0.19,
                               .r = 0.0095, .bark = wood.lerp(grey, 0.45), .rough = 0.12, .foot = 0.14, .crook = 0.5,
                               .sag = 0.05, .has_elbows = true}).grow();
  const std::array tints{b.base, Colour("#567a30"), Colour("#6f8f3a"), Colour("#4a6a34")};
  const auto addWire = [&](const V3& start, const V3& d, double length, int n, double r, int seed) {
    // Alternate bends lie in a plane that slowly turns along the twig.
    std::vector<V3> points{start};
    const Frame ring(d);
    const double step = length / n;
    for (int j = 1; j <= n; j++) {
      const V3 out = ring(seed + 0.6 * j) * ((j % 2 ? 0.95 : -0.95) * (0.8 + 0.4 * b.rng()));
      V3 next = points.back() + (d + out).normalized() * (step * (1.1 + 0.4 * b.rng()));
      next.y = max(0.01, next.y);
      points.push_back(next);
    }
    b.sweep([&](double t) {
      const double x = min(n - 1e-6, max(0.0, t * n));
      const size_t k = size_t(x);
      return points[k].lerp(points[k + 1], x - double(k));
    }, [&](double t) { return r * (1 - 0.55 * t); }, wood.lerp(grey, 0.6 * b.rng()), {.rows = n, .cols = 3});
    return points;
  };
  for (const Shoot& e : shoots) {
    const int i = e.k, n = int(clamp(rounded(e.length / 0.026), 4, 10));
    std::array<std::vector<V3>, 3> wires;
    wires[0] = addWire(e.start, (e.stop - e.start).normalized(), e.length, n, 0.0023, i);
    for (int j = 0; j < 2; j++) {
      const V3 out = Frame(e.d)(i * 1.3 + j * 2.7);
      wires[size_t(j) + 1] = addWire(wires[0][size_t(max(1, n - 2 - 2 * j))], (out + e.d * 0.15).normalized(), 0.12, 5,
                                     0.0015, i + j);
    }
    for (int w = 0; w < 3; w++) {
      const std::vector<V3>& points = wires[size_t(w)];
      const int last = int(points.size()) - 1;
      for (int j = max(1, last - 5); j <= last; j++) {
        const V3& at = points[size_t(j)];
        const int leaves = j == last ? 2 : (i + j + w) % 3 ? 1 : 0;
        for (int h = 0; h < leaves; h++) {
          const double a = i + j * 2.4 + h * 2.2 + b.random();
          const V3 d = polar(a, 1, 0.35 + 0.6 * b.random()).normalized();
          const double length = 0.0185 * (0.75 + 0.5 * b.rng());
          const Colour hue = b.rng() < 0.05 ? bronze : tints[size_t(i + j + h) % 4];
          addLeaf(b, at, d, length, 0.0062, b.varied(hue, 0.35), {0.14, 0.9, 1, 0.42},
                  {.cols = 1, .droop = 0, .light = {0.8, 1.1}});
        }
        const int q = (i * 5 + w * 3 + j) % 9;
        if (e.deep > 0.35 && q == 2) {
          const V3 d = polar(azimuth(e.stop) + 0.7 * b.random(), 1, 0.75).normalized(), seat = at + d * 0.009;
          const Frame ring(d);
          addTwig(b, line(at, seat), 0.0008, 0.0012, silver, 1, 3);
          for (int h = 0; h < 5; h++)
            addLeaf(b, seat, (ring(h * tau / 5) + d * 0.22).normalized(), 0.0112, 0.0031, b.accent, {0.5, 1, 0.12},
                    {.cols = 1, .tile = 2, .droop = 0.04, .light = {1, 1.12}});
          b.bead(seat + d * 0.001, 0.0018, 0.0016, Colour("#e58a1c"), {.axis = d, .rows = 2, .cols = 4});
        } else if (q == 7 && w == 1 && i % 3 == 0) {
          const V3 seat = at + upward * -0.012;
          addTwig(b, line(at, seat), 0.0007, 0.0007, wood, 1, 3);
          b.bead(seat + upward * -0.003, 0.0042, 0.0048, berry, {.rows = 4, .cols = 6});
        }
      }
    }
  }
}

}  // namespace

Form newZealandScrubForm(const Row& nature) {
  const std::string_view f = nature.text("form");
  return f == "harakeke" || f == "wharariki" ? flax
         : f == "koromiko" || f == "napuka"  ? hebe
         : f == "whipcord"                   ? whipcord
         : f == "kakabeak"                   ? kakabeak
         : f == "matagouri"                  ? matagouri
         : f == "wireNetting"                ? netting
                                             : nullptr;
}

}  // namespace treegen
