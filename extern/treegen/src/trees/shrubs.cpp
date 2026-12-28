// Shrubs: woody stems from one root, with flowers and berries of many kinds. Ported from plants/shrub.js.
#include <algorithm>

#include "../plants/surfaces.hpp"
#include "shrub_blooms.hpp"

namespace treegen {

namespace {

// One shoot and what there is to know for the flowers on it.
struct Sprig {
  const Limb& shoot;
  V3 base, tip;
  double azimuth;  // of the stem
  double angle;    // of the fork
  double v;        // how far along the stem the fork begins
  double light;
  int number;     // of this shoot on its fork
  int parity;     // of stem, fork and shoot
  double radius;  // of the stem
};

// The flowers here are those of species that have no style in tables::shrub_styles. Species with a style get here only
// when another organ is chosen. JavaScript then still goes through their older flowers without showing them, and the
// random numbers that takes shift every later leaf. So `dress` draws as many, with the same odds.
class Shrub {
 public:
  explicit Shrub(Grower& grow)
      : grow_(grow),
        p_(grow.p),
        row_(*grow.kind.bush),
        build_(tables::shrub_habits(p_.species)),
        blooms_(grow),
        bloom_(row_.text("bloom")) {
    unit_ = p_.height * p_.leaf_size * 0.1 * row_.number("flowerScale", 1);
  }
  void stem(const Limb& trunk, int i, double a);

 private:
  // Exact, because flower cards edge-on to their normal turn round with the last bit of where a shoot ends.
  static V3 radial(double angle) { return {exact::cos(angle), 0, exact::sin(angle)}; }
  Limb limb(const Node& from, const V3& step, double radius, int segments, int sides, int level, double arch = 0,
            double end = 0) {
    return grow_.wood.limb(from, step, radius, segments, sides, level, arch, end);
  }
  void blade(const V3& base, const V3& dir, const V3& side, double size, const V3& cluster, double light, double width,
             int tile = -1) {
    grow_.leaves.blade(base, dir, side, size, cluster, light, width, true, tile);
  }
  double r() { return grow_.r(); }
  double j() { return grow_.j(); }
  double draw() { return grow_.leaves.random(); }
  bool isSparse() const { return p_.variant == "sparse"; }

  void joints(const Limb& stem, double radius);
  void skirt(const Limb& stem, double a, double radius);
  V3 stemStep(double u, double a, double reach, const V3& origin);
  void dress(const Sprig& twig, const Limb& fork);
  void caper(const Sprig& twig);
  void stalk(const Sprig& twig);
  void pincushion(const Sprig& twig);
  void berries(const Sprig& twig);
  void bells(const Sprig& twig);
  void lantern(const Sprig& twig);
  void pendant(const Sprig& twig, double scale);
  void head(const Sprig& twig, double scale);

  Grower& grow_;
  const Recipe& p_;
  const Row &row_, &build_;  // `build_` tells what departs from the usual thicket of slender, leafy canes
  ShrubBlooms blooms_;
  std::string_view bloom_, habit_;
  double unit_;
  double spread_ = 0;  // of the whole shrub, for its height
  double lively_ = 1;  // dark leaves get more light, so that they keep some shape in the shade
};

// Where a stem goes from its foot. The outer ones spread and arch, the inner ones fill the top of the mound.
V3 Shrub::stemStep(double u, double a, double reach, const V3& origin) {
  const double h = p_.height;
  const std::string_view name = p_.species;
  const bool is_hedge = p_.variant == "hedge";
  V3 step = radial(a) * (reach * (0.58 + p_.irregularity * r() * 0.17));
  step.y = h * (0.72 - (1 - p_.lift) * u * 0.94 + 0.064 * r()) - origin.y;
  if ((name == "Common Box" && !is_hedge) || bloom_ == "rays" || bloom_ == "single" || bloom_ == "flat" ||
      bloom_ == "panicle")
    step.y = h * (0.74 - 0.41 * u + 0.035 * r());
  if (is_hedge) {
    step.x = 1.56 * reach * exact::cos(a);
    step.z = 0.41 * reach * exact::sin(a);
    step.y = h * (0.68 + 0.04 * r()) - origin.y;
  }
  if (habit_ == "prostrate") {
    step *= 1.94;
    step.y = h * (0.35 - 0.29 * u + 0.046 * r()) * build_.number("trailing", 1);
  } else if (habit_ == "fountain") {
    step *= 1.34;
    step.y = h * (0.77 - 0.48 * u + 0.06 * r());
    if (name == "Pilu") step.y -= h * 0.071;
  } else if (habit_ == "vase") {
    step *= 1.21;
    step.y = h * (0.71 - 0.11 * u + 0.09 * r());
  } else if (habit_ == "columnar") {
    step *= 0.47;
    step.y = h * (0.78 - 0.21 * u + 0.08 * r());
  } else if (habit_ == "cushion") {
    step.y = h * (0.63 * std::sqrt(1 - 0.93 * u) + 0.024 * r());
  } else if (habit_ == "layered") {
    step *= 1.12;
    step.y = h * (0.71 - 0.17 * std::floor(3 * u) + 0.04 * r());
  }
  const auto widen = [&](double by) {
    step.x *= by;
    step.z *= by;
  };
  // Some species have a shape of their own, unless somebody trained them.
  if (habit_ == row_.text("architecture") && !is_hedge) {
    if (name == "Common Box") {
      step.y = h * (0.73 - 0.21 * u * u + 0.055 * r()) - origin.y;
    } else if (name == "Rosemary") {
      widen(1.22);
      step.y = h * (0.86 - 0.36 * u + 0.128 * r()) - origin.y;
    } else if (name == "Big Sagebrush") {
      widen(1.18);
      step.y = h * (0.74 - 0.32 * u + 0.19 * r()) - origin.y;
    } else if (name == "Dwarf Birch") {
      widen(1.19);
      step.y = h * (0.39 - 0.28 * u + 0.083 * r()) - origin.y;
    }
  }
  if (name == "Ber" && habit_ == "cushion") widen(1.58);
  if (bloom_ == "capparis" || name == "Gugal") widen(1.24);
  if (bloom_ == "capparis") step.y *= 0.94;
  return step;
}

// Swollen joints ring the canes at every bend.
void Shrub::joints(const Limb& stem, double radius) {
  for (int k = 1; k < 10; k++) {
    const Node joint = stem.at(k / 10.0);
    const V3 step = stem.at(std::min(1.0, (k + 0.16) / 10)) - joint;
    const double size = radius * (1.1 - 0.45 * k / 10);
    for (const double side : {-0.7, 0.7}) limb(joint, step * side, size, 2, 7, 3, 0, 0.7);
  }
}

// Low side shoots clothe the foot of the canes, which otherwise stand bare.
void Shrub::skirt(const Limb& stem, double a, double radius) {
  const double h = p_.height, spread = spread_;
  const bool is_arching = habit_ == "fountain", is_bare = bloom_ == "forsythia" && blooms_;
  const double amount = (isSparse() ? 0.4 : 1) * (bloom_ == "bracts" ? 0.6 : is_arching ? 1.6 : 1.3);
  int k = 0;
  for (const double t : is_arching ? std::vector{0.04, 0.09, 0.15, 0.22} : std::vector{0.07, 0.16}) {
    const Node base = stem.at(t);
    const double angle = a + (k % 2 ? 1 : -1) * (0.5 + 0.5 * r());
    V3 reach = radial(angle) * (h * spread * (0.27 + 0.13 * r()));
    if (p_.variant == "hedge") reach.z *= 0.46;
    reach.y = std::max(h * (0.03 + 0.05 * r()), 0.05 * h - base.y);
    const Limb low = limb(base, reach, radius * 0.24, 5, 3, 2, 0.16);
    if (is_bare)
      blooms_.grow(low, k);
    else if (!blooms_.isLeafless())
      grow_.leaves.spray(low, base, 0.84 * lively_, amount, 0.2);
    k++;
  }
}

void Shrub::stem(const Limb& trunk, int i, double a) {
  const Recipe& p = p_;
  const double h = p.height, u = (i + 0.45) / p.branches;
  const std::string_view variant = p.variant;
  const bool is_usual = variant == "natural" || variant == "sparse" || variant == "compact" || variant == "spreading";
  habit_ = is_usual ? row_.text("architecture") : variant;
  const bool is_low = habit_ == "prostrate", is_arching = habit_ == "fountain", is_upright = habit_ == "columnar";
  const bool is_vase = habit_ == "vase", is_cushion = habit_ == "cushion", is_hedge = variant == "hedge",
             is_pendant = bloom_ == "pendant";
  const bool is_ber = p.species == "Ber", is_pilu = p.species == "Pilu", is_gugal = p.species == "Gugal";
  const bool is_kerda = bloom_ == "capparis", is_aak = bloom_ == "calotropis",
             is_box = p.species == "Common Box" && !is_hedge;
  const double spread = spread_ = p.spread * (variant == "compact" ? 0.7 : variant == "spreading" ? 1.26 : 1);
  const double reach = std::sqrt(u) * h * spread;
  V3 origin = radial(a) * (reach * (is_low ? 0.68 : is_vase ? 0.09 : is_arching ? 0.16 : is_hedge ? 0.53 : 0.28));
  origin.y = -0.008 * h;
  if (is_kerda || is_gugal || is_aak) origin *= 0.44;
  origin.x += p.lean * h * 0.12;
  if (is_hedge) origin.z *= 0.46;
  V3 step = stemStep(u, a, reach, origin);
  const bool is_desert = is_gugal || is_kerda || is_pilu || is_ber || is_aak, has_caudex = row_.number("caudex") != 0;
  const double radius = p.radius *
                        ((is_gugal   ? 0.72
                          : is_kerda ? 0.55
                                     : 0.3) +
                         0.18 * r()) *
                        (is_desert || has_caudex ? 1 : 0.74 * build_.number("stout", 1));
  if (has_caudex) {
    // The stems stand on the shoulder of a swollen trunk.
    origin = trunk.at(0.98 - 0.38 * u);
    step.y = std::max(0.13 * h, step.y - origin.y);
  } else if (u > 0.24) {
    const Node foot = trunk.at(0.16);
    limb(foot, origin - foot, radius * 1.3, 4, 5, 1, 0.03, 0.6);
  }
  const double arch = is_arching ? (is_pilu ? 0.36 : 0.48) : is_vase ? -0.22 : is_low ? 0.04 : -0.046;
  const Limb stem = limb(origin, step, radius, 10, 7, 1, arch);
  if (const double swelling = build_.number("joints")) joints(stem, radius * swelling);
  const Colour leaf = Colour(p.leaf).toSrgb();
  const double luma = 0.3 * leaf.r + 0.59 * leaf.g + 0.11 * leaf.b;
  lively_ = std::min(1.45, std::pow(std::max(1.0, 0.37 / std::max(luma, 0.05)), 0.85)) * build_.number("light", 1);
  if (!is_low && !has_caudex && !build_.number("leggy") && !is_desert && bloom_ != "catkin") skirt(stem, a, radius);
  for (int k = 0; k < int(p.forks); k++) {
    const double v = (k + 0.72 + 0.2 * r()) / p.forks, sign = k % 2 ? 1 : -1;
    const Node start = stem.at(p.start + (1 - p.start) * v);
    const double angle = a + sign * (1.38 - 0.83 * v + 0.43 * r());
    V3 branch = radial(angle) * (h * spread * (0.67 - 0.5 * v + 0.15 * r()));
    if (is_hedge) branch.z *= 0.46;
    branch.y = h * (0.012 + 0.23 * p.lift + 0.074 * r() - 0.115 * u + 0.08 * v);
    if (is_box) {
      // Clipped to a round outline.
      const double y = 0.5 + 0.39 * exact::cos(PI * u) + 0.105 * (v - 0.5);
      V3 end = radial(a + sign * (0.21 + 0.32 * u)) * (h * (spread * 0.86 * std::sqrt(1 - square((y - 0.5) / 0.5))));
      end.y = y * h;
      branch = end - start;
    }
    if (is_low) {
      branch *= 1.3;
      branch.y = h * (0.043 + 0.062 * v) * build_.number("trailing", 1);
    } else if (is_arching) {
      branch.y += h * (0.16 - 0.35 * v) * u;
    } else if (is_upright) {
      branch *= 0.57;
      branch.y += 0.126 * h;
    } else if (is_vase) {
      branch.y += h * 0.055;
    } else if (habit_ == "layered") {
      branch.y *= 0.47;
    }
    if (is_gugal) branch.y *= 0.73;
    if (is_ber && is_cushion) {
      branch = {branch.x * 1.23, h * (0.36 - 0.38 * u + 0.058 * r()), branch.z * 1.23};
      // A single fork must not carry one tuft far out of the mound.
      const double excess = std::hypot(start.x + branch.x, start.z + branch.z) / (0.96 * h);
      if (excess > 1) {
        branch.x = (start.x + branch.x) / excess - start.x;
        branch.z = (start.z + branch.z) / excess - start.z;
      }
    }
    if (is_pilu && is_arching) {
      branch.y -= h * (0.02 + 0.24 * u);
      branch *= 1.28;
    }
    if (is_kerda) branch.y += h * (0.023 + 0.067 * r());
    if (is_pilu || is_ber) branch.y = std::max(branch.y, 0.085 * h - start.y);
    const Limb fork = limb(start, branch, radius * (0.56 - 0.35 * v) * (is_kerda ? 0.65 : 1), 6, 5, 2,
                           is_arching   ? (is_pilu ? 0.22 : 0.36)
                           : is_pendant ? 0.29
                           : is_low     ? 0.015
                                        : 0.11);
    if (is_ber || is_gugal || is_kerda) {
      // Spurs belong to the branch and stay when there are no leaves.
      for (const double t : {0.36, 0.72}) {
        V3 spur = radial(angle + (t < 0.5 ? 1.4 : -1.4)) * (h * (is_gugal ? 0.036 : 0.014));
        spur.y = h * 0.009 * r();
        limb(fork.at(t), spur, h * 0.0011, 2, 3, 3, is_ber ? -0.14 : 0);
      }
    }
    if (is_aak) {
      // Pairs of broad leaves below a cluster of flowers.
      grow_.leaves.spray(fork, start, 0.76 + 0.27 * v, isSparse() ? 0.21 : 0.42);
      if (blooms_)
        blooms_.grow(fork, 2);
      else if (p.shape == "bloom")
        draw();
      continue;
    }
    const int shoots = is_kerda ? 9 : is_gugal ? 3 : 5;
    for (int m = 0; m < shoots; m++) {
      const Node base = fork.at(shoots == 5 ? 0.18 + 0.18 * m : 0.9 * (m + 1) / shoots);
      V3 twig = radial(angle + m * 2.4) * (h * (0.092 + 0.048 * r()));
      twig.y = h * (0.066 + 0.082 * p.lift + 0.076 * r() - 0.063 * u);
      if (is_pendant) twig.y *= 1 - 1.75 * m / 4;
      if (row_.number("berries") && m >= 3) twig *= 1.33;
      if (bloom_ == "bracts" && m == 4) twig *= 1.62;
      if (row_.number("bellScale") && m >= 3) twig *= 1.28;
      if (is_box) twig *= 0.58;
      if (is_low) twig.y += 0.052 * h * (build_.has("trailing") ? -0.7 : 1);
      if (is_arching) twig.y -= 0.055 * h * v;
      if (is_hedge) twig.z *= 0.55;
      if (is_ber && is_cushion) twig.y *= 0.68;
      if (is_pilu) {
        twig *= 0.68;
        twig.y = std::max(0.059 * h - base.y, -h * (0.19 + 0.29 * u + 0.11 * r()));
      }
      if (is_kerda) {
        twig *= 1.28;
        twig.y = h * (0.097 + 0.11 * r() - 0.094 * u);
      }
      const Limb shoot =
          limb(base, twig, std::max(0.0004, radius * (is_gugal ? 0.19 : 0.14)) * build_.number("twigs", 1),
               is_pilu || is_kerda ? 6 : 3, 3, is_kerda || is_gugal || is_pilu ? 2 : 3, is_pilu ? 0.21 : 0.04,
               is_kerda ? 0.42 : 0);
      const double light = (0.84 + 0.33 * v + 0.15 * r()) * lively_;
      dress({shoot, base, shoot.points.back(), a, angle, v, light, m, i + 2 * k + m, radius}, fork);
    }
  }
}

// Leaves and flowers on one shoot.
void Shrub::dress(const Sprig& t, const Limb& fork) {
  const Recipe& p = p_;
  Foliage& leaves = grow_.leaves;
  const bool is_sparse = isSparse(), is_blooming = p.shape == "bloom";
  if (bloom_ == "catkin") {
    // Silver buds that sit on bare wood in spring.
    if (blooms_) blooms_.grow(t.shoot, t.number);
    return;
  }
  if (bloom_ == "capparis") return caper(t);
  if (p.species == "Gugal") {
    if (draw() < (is_sparse ? 0.26 : 0.64)) leaves.spray(t.shoot, t.base, t.light, 0.28);
    return;
  }
  if (bloom_ == "forsythia" && is_blooming) {
    // Flowers before its leaves open. Other organs in their place stand on a few leaves.
    if (t.number == 0) {
      if (blooms_)
        blooms_.grow(fork, 0);
      else
        leaves.spray(t.shoot, t.base, t.light, 0.24);
    }
    if (blooms_) return blooms_.grow(t.shoot, t.number);
    for (int node = 0; node < 5; node++)
      if (draw() <= p.density * (is_sparse ? 0.32 : 0.82)) draw();
    return;
  }
  // Mezereon flowers on bare wood, below one tuft of young leaves per shoot.
  const bool is_leafless = blooms_.isLeafless();
  if (!is_leafless || t.number > 2) {
    const double amount = bloom_ == "globe" ? 0.6 : bloom_ == "bracts" ? (t.number == 4 ? 0.19 : 0.64) : 1.26;
    leaves.spray(t.shoot, t.base, t.light, (is_sparse ? 0.43 : 1) * amount);
  }
  if (t.number == 0) {
    if (is_leafless)
      blooms_.grow(fork, 0);
    else
      leaves.spray(fork, fork[0], t.light, 0.97);
  }
  if (blooms_) return blooms_.grow(t.shoot, t.number);
  if (bloom_ == "rings" || bloom_ == "cylinder") return stalk(t);
  if (bloom_.empty() || !is_blooming || !p.density) return;
  if (bloom_ == "lacecap") {
    if (t.number >= 3) draw();
    return;
  }
  if (bloom_ == "bracts") {
    if (t.number >= 4) draw();
    return;
  }
  if (bloom_ == "pincushion") return pincushion(t);
  if (row_.number("berries")) return berries(t);
  if (bloom_ == "bells" || bloom_ == "trumpets") {
    if (t.number >= 3 && draw() < 0.48 * p.density * (is_sparse ? 0.48 : 1)) bells(t);
    return;
  }
  if (bloom_ == "lantern") return lantern(t);
  if (bloom_ == "rays") {
    if (t.number >= 2 && draw() < 0.55 * p.density * (is_sparse ? 0.48 : 1)) leaves.random.skip(2);
    return;
  }
  const double odds = bloom_ == "pendant"  ? 0.78
                      : bloom_ == "sphere" ? 0.18
                      : bloom_ == "single" ? 0.87
                      : bloom_ == "protea" ? 0.1
                      : bloom_ == "candle" ? 0.085
                      : bloom_ == "spire"  ? 0.88
                                           : 0.26;
  if (draw() > odds * (0.34 + t.v) * p.density * (is_sparse ? 0.48 : 1) * row_.number("flowerFrequency", 1)) return;
  const double scale = unit_ * (bloom_ == "spire" ? 1.84 : 1);
  const int hidden = bloom_ == "sphere"    ? 58
                     : bloom_ == "panicle" ? 14
                     : bloom_ == "globe"   ? 23
                     : bloom_ == "flat"    ? 21
                     : bloom_ == "single"  ? 3
                                           : 0;
  if (hidden)
    leaves.random.skip(3 * hidden);
  else if (bloom_ == "pendant")
    pendant(t, scale);
  else
    head(t, scale);
}

// The shoots of a caper are green and bear no leaves. They stay when the flowers are gone.
void Shrub::caper(const Sprig& t) {
  const double h = p_.height;
  for (int n = 0; n < 3; n++) {
    const double bearing = t.angle + n * 2.4 + t.number;
    const Node joint = t.shoot.at(0.26 + n * 0.28);
    V3 step = radial(bearing) * (h * (0.064 + r() * 0.026));
    step.y = h * (0.037 + 0.065 * r());
    const Limb tip = limb(joint, step, h * 0.00123, 3, 3, 3, 0.045, 0.35);
    if (!p_.density || draw() > p_.density * (isSparse() ? 0.035 : 0.137)) continue;
    const V3 dir = (radial(bearing) + up * (0.58 + j())).normalized();
    for (int plane = 0; plane < 2; plane++)
      blade(tip.at(0.76), dir, radial(bearing + PI / 2).turned(dir, plane * PI / 2), h * p_.leaf_size * 0.111, joint,
            t.light * 1.49, 0.49, plane);
  }
}

// What stays of whorls and bottlebrushes without their flowers.
void Shrub::stalk(const Sprig& t) {
  if (t.number < 3 || t.parity % 4 == 0) return;
  const bool is_ring = bloom_ == "rings";
  const V3 axis = (radial(t.angle) * (is_ring ? 0.22 : 0.79) + up).normalized();
  const double length = p_.height * row_.number("leafSize") * 0.1 * (is_ring ? 5.3 : 3.8);
  limb(t.shoot.end(), axis * length, t.radius * 0.094, 4, 3, 3);
  if (p_.shape == "bloom" && p_.density && draw() <= 0.83 * p_.density * (isSparse() ? 0.46 : 1))
    grow_.leaves.random.skip(is_ring ? 36 : 64);
}

// Long curved styles, each of two pieces and with a small tip. Those outside bend the most.
void Shrub::pincushion(const Sprig& t) {
  if (t.number < 4 || draw() > 0.64 * p_.density * (isSparse() ? 0.46 : 1)) return;
  for (int n = 0; n < 37; n++) {
    const double s = std::sqrt((n + 0.5) / 37), bearing = n * 2.4 + t.angle;
    const V3 side = radial(bearing + PI / 2), out = radial(bearing) * (1.63 * s), first = (out + up).normalized();
    const V3 joint = t.tip + first * (unit_ * 0.89);
    blade(t.tip, first, side, unit_ * 0.934, t.tip, t.light, 0.134, 0);
    const V3 second = (radial(bearing) * (0.39 * s) + up).normalized();
    const double length = unit_ * (0.964 + 0.18 * j());
    blade(joint, second, side, length, t.tip, t.light * 1.23, 0.094, 0);
    blade(joint + second * (length * 0.89), second, side, unit_ * 0.284, t.tip, t.light * 1.47, 0.424, 1);
  }
}

// In whorls along the shoot, or in one head at its end.
void Shrub::berries(const Sprig& t) {
  if (t.number < 3 || draw() > 0.81 * p_.density * (isSparse() ? 0.45 : 1)) return;
  const int nodes = int(row_.number("nodes")), count = int(row_.number("berries"));
  for (int n = 0; n < nodes; n++) {
    const V3 joint = t.shoot.at(1 - n * 0.205);
    for (int k = 0; k < count; k++) {
      const double bearing = t.angle + 2.4 * k + n;
      V3 dir = radial(bearing);
      dir.y = nodes == 1 ? 0.78 - 0.087 * k : -0.36 + 0.22 * (k % 3);
      dir = dir.normalized();
      const double size = unit_ * row_.number("fruitScale", 1) * (count < 4 ? 1.04 : 0.676) * (1 + 0.12 * j());
      const V3 side = radial(bearing + PI / 2);
      for (int plane = 0; plane < 2; plane++)
        blade(joint, dir, side.turned(dir, plane * PI / 2), size, t.tip, t.light * 1.29, 0.415, k % 2);
    }
  }
}

// Bells that hang from one arching spray, or long trumpets from one bud. Every tube is two crossed cards.
void Shrub::bells(const Sprig& t) {
  const bool is_bell = bloom_ == "bells";
  const double scale = unit_ * row_.number("bellScale", 1);
  const int count = is_bell ? 10 : 6;
  const V3 outward = radial(t.angle);
  V3 last = t.tip;
  for (int i = 0; i < count; i++) {
    const double s = double(i + 1) / count;
    V3 point = t.tip, dir = radial(t.angle + 2.4 * i);
    if (is_bell) {
      point += outward * (scale * 1.8 * s);
      point.y += scale * (0.48 * exact::sin(PI * s) - 0.98 * s * s);
      const V3 stalk = point - last;
      blade(last, stalk.normalized(), radial(t.angle + PI / 2), stalk.length() * 1.1, t.tip, t.light, 0.086, 1);
      last = point;
      dir.y = -1.8;
    } else {
      dir.y = 0.2 + 0.93 * s;
      dir += outward * 0.65;
    }
    dir = dir.normalized();
    const V3 across = dir.cross(up).normalized();
    const double length = scale * (is_bell ? 0.84 - 0.28 * s : 1.6 + 0.32 * j());
    for (int plane = 0; plane < 2; plane++)
      blade(point, dir, across.turned(dir, plane * PI / 2), length, t.tip, t.light * 1.26, is_bell ? 0.34 : 0.24,
            is_bell ? 0 : plane);
  }
}

// Pink threads that hang above a shorter, yellow half.
void Shrub::lantern(const Sprig& t) {
  if (t.number < 3 || draw() > 0.32 * p_.density * (isSparse() ? 0.48 : 1)) return;
  const V3 down = (radial(t.angle) * 0.23 - up).normalized();
  for (int n = 0; n < 24; n++) {
    const double s = n / 24.0;
    const V3 dir = (radial(n * 2.4 + t.angle) + down * 0.46).normalized();
    blade(t.tip + down * (unit_ * (0.44 + 2.5 * s)), dir, dir.cross(down).normalized(),
          unit_ * (s < 0.62 ? 0.96 : 0.64), t.tip, t.light * 1.4, 0.29, s < 0.62 ? 0 : 1);
  }
}

// Flowers that hang from a long tube, such as fuchsias.
void Shrub::pendant(const Sprig& t, double scale) {
  const V3 down = V3{0.09 * j(), -1, 0.09 * j()}.normalized(), side = radial(t.azimuth + j());
  const double length = row_.number("tubeLength", 1.08) * scale, funnel = row_.number("funnel");
  if (funnel) {
    for (int i = 0; i < 3; i++)
      blade(t.tip, down, radial(t.azimuth + i * PI / 3), length, t.tip, t.light * 1.37, funnel, 0);
    return;
  }
  const V3 base = t.tip + down * length;
  blade(t.tip, down, side, length + scale * 0.07, t.tip, t.light, 0.07, 0);
  if (row_.number("tubeLength"))
    blade(t.tip, down, side.cross(down).normalized(), length + scale * 0.07, t.tip, t.light, 0.07, 0);
  for (int q = 0; q < 4; q++) {
    const V3 out = (radial(t.azimuth + q * PI / 2) + down * 0.68).normalized(),
             tangent = radial(t.azimuth + (q + 1) * PI / 2);
    blade(base, out, tangent, scale * 1.17, t.tip, t.light * 1.42, 0.22, 0);
    blade(base, (down + out * 0.29).normalized(), tangent, scale * 1.25, t.tip, t.light * 1.58, 0.32, 1);
  }
}

// Domes, spikes and rings of bracts, all from florets in a spiral.
void Shrub::head(const Sprig& t, double scale) {
  const bool is_candle = bloom_ == "candle", is_spire = bloom_ == "spire", is_protea = bloom_ == "protea";
  const int count = is_protea ? 56 : is_candle ? 34 : is_spire ? 13 : 5;
  for (int f = 0; f < count; f++) {
    const double s = (f + 0.5) / count, bearing = f * 2.4 + t.azimuth + j() * 0.18;
    V3 dir = radial(bearing), point = t.tip;
    double size, width = 0.55;
    int tile = -1;
    if (is_candle || is_spire) {
      point.y += scale * s * (is_candle ? 3.3 : 2.1);
      size = is_candle ? 1.04 : 0.62;
      dir.y = 0.34;
    } else if (is_protea) {
      // A pale dome within a ring of pink bracts.
      const bool is_core = f < 30;
      const double radius = is_core ? std::sqrt(f / 30.0) * 0.88 : 0.86 + 0.38 * (f - 30) / 26;
      point += dir * (scale * radius);
      dir *= is_core ? 0.09 : 0.15 + 0.5 * (f - 30) / 26;
      dir.y = 1;
      size = is_core ? 2.1 - 0.52 * radius * radius : 1.83;
      width = is_core ? 0.112 : 0.234;
      tile = is_core ? 1 : 0;
    } else {
      dir.y = 1.5 - s * 1.4;
      point += dir * (scale * std::sqrt(s) * 0.96);
      point.y += scale * 1.16 * (1 - s);
      size = 1.24;
    }
    dir = dir.normalized();
    const V3 side = radial(bearing + PI / 2).turned(dir, 0.46 * j());
    const double length = scale * size * (1 + 0.19 * j());
    blade(point + up * (0.08 * scale), dir, side, length, t.tip, t.light * 1.24, width, tile);
  }
}

}  // namespace

void growShrubStem(Grower& grow, const Limb& trunk, int i, double a) { Shrub(grow).stem(trunk, i, a); }

}  // namespace treegen
