// The shoots of all conifers that are neither pines nor spruces: firs, cedars, larches, cypresses, yews and more.
// Ported from branchlet.js.
#include <span>

#include "conifer.hpp"

namespace treegen {

using std::abs, std::cos, std::max, std::min, std::pow, std::sin;

namespace {

constexpr double golden = 2.399963;  // the angle from one needle to the next around a twig

class BranchletGrower {
 public:
  BranchletGrower(const Recipe& recipe, const LeafProfile& profile, int tile)
      : recipe_(recipe), profile_(profile), kind_(*profile.branchlet), tile_(tile),
        random_(recipe.seed + 9901 + 7297 * tile) {}
  ConiferShoot grow();

 private:
  bool is(std::string_view layout) const { return kind_.layout == layout; }
  double jitter() { return random_() * 2 - 1; }
  V3 leader(double t) const;  // the stem

  // The parts of a shoot, from the stem out. `start` and `end` say where along its branch a twig lies.
  void sprays();
  void sideShoot(int i, const V3& node, double t);
  void pairedShoots(const V3& node, const V3& tip);
  void fork(int k, const V3& from, const V3& node, const V3& tip, int flank);
  void twig(const V3& a, const V3& b, bool is_main, double start, double end);

  // What grows on a twig.
  struct Twig {
    V3 a{}, b{}, axis{}, side{}, face{};
    double run, start, end, angle;
    V3 at(double t) const { return a.lerp(b, t); }
    double age(double t) const { return start + (end - start) * t; }
  };
  void blade(const Twig& twig, const V3& root, double azimuth, double tilt, double reach, double age);
  void feather(const Twig& twig);
  void threeScales(const Twig& twig);
  void scalePairs(const Twig& twig);
  void rosettes(const Twig& twig, bool is_main);
  void needles(const Twig& twig);

  // Shrinks a shoot that reaches out of its quarter of the picture.
  void fit();

  const Recipe& recipe_;
  const LeafProfile& profile_;
  const Branchlet& kind_;
  const int tile_;
  Random random_;
  ConiferShoot shoot_;

  const bool is_larch_ = is("larch"), is_fir_ = is("fir"), is_trimerous_ = is("trimerous"), is_whorl_ = is("whorl"),
             is_ranks_ = is("ranks"), is_sequoia_ = is("sequoia"), is_opposite_ = is("opposite"),
             is_coastal_ = is("coastal"), is_yew_ = is("yew");
  const bool is_cypress_ = is("cypress") || is_trimerous_, is_fan_ = is("fan") || is_cypress_;
  const bool is_spur_ = is("spur") || is_larch_, is_awl_ = is("awl") || is_sequoia_;
  const bool is_feather_ = is_opposite_ || is("alternate") || is_coastal_ || is_yew_;
  // Bunya pine has long ropes without branches that hang side by side.
  const bool is_ropes_ = is("lance") && !kind_.forks;
  const double size_ = kind_.size, width_ = kind_.width;
  const bool has_short_scales_ = is_awl_ && size_ < 0.007;
  // The shoots of a low shrub are thinner in proportion, and still green.
  const double girth_ = min(1.0, kind_.length / 0.3);
  const double density_ = profile_.pairs.value_or(10) / (is_whorl_ || is_spur_ ? 6 : 14);
  const double rise_ = profile_.rise.value_or(0.34);
  const double span_ = *profile_.width * kind_.aspect * kind_.length;
  // The first two random numbers are drawn here, in this order.
  const double bend_ = profile_.bend.value_or(0) + jitter() * (is_ranks_ ? 0.085 : 0.16);
  const double phase_ = random_() * PI * 2;
  const double peak_ = 0.96 * kind_.length - size_ * (is_whorl_ ? 1.05 : is_ranks_ ? 0.4 : 1);  // height of the stem
};

V3 BranchletGrower::leader(double t) const {
  return {span_ * (bend_ * t + (is_ranks_ ? 0.24 : 0.085) * sin(PI * t)), peak_ * t,
          span_ * (is_fan_ ? -0.34 * t * t : t * t * 0.21 - 0.07 * t)};
}

// --- Needles ------------------------------------------------------------------

void BranchletGrower::blade(const Twig& twig, const V3& root, double azimuth, double tilt, double reach, double age) {
  const V3 radial = twig.side * cos(azimuth) + twig.face * sin(azimuth);
  const V3 dir = radial * cos(tilt) + twig.axis * sin(tilt);
  ConiferShoot::Needle& needle = shoot_.needles.emplace_back(root, root + dir * reach);
  if (shoot_.has_joints)
    needle.joint = root.lerp(needle.b, 0.51) + twig.axis * (reach * (is_awl_ ? -0.13 : 0.035));
  needle.light = 0.23 + 0.49 * age + 0.18 * dir.z + jitter() * 0.18;
  needle.radius = width_ * (0.92 + 0.13 * random_());
}

// Flat sprays. Dawn redwood has opposite short shoots and opposite leaves. Those of bald cypress and coast redwood
// alternate.
void BranchletGrower::feather(const Twig& twig) {
  const double spacing = width_ * (is_opposite_ ? 3.62 : is_coastal_ ? 1.68 : 2.5);
  const int count = int(max(1.0, rounded(twig.run * min(1.4, density_) / spacing)));
  for (int i = 0; i < count; i++) {
    const double t = (i + 0.46 + jitter() * 0.1) / count, age = twig.age(t);
    if (age < 0.054) continue;
    const V3 root = twig.at(t);
    const double reach = size_ * (0.59 + 0.42 * pow(sin(PI * age), 0.72)) * (1 + 0.09 * jitter());
    const double pitch = rise_ + 0.51 * pow(age, 6) + (is_opposite_ ? 0.15 : 0.07) * jitter();
    const double roll = (is_coastal_ ? 0.29 : is_yew_ ? 0.185 : 0.13) * jitter();
    const double sign = i % 2 ? PI : 0;
    blade(twig, root, sign + roll, pitch, reach, age);
    if (is_opposite_) blade(twig, root, PI - sign - roll, pitch, reach * (0.95 + 0.13 * jitter()), age);
  }
}

// Patagonian cypress has three equal scales at a node. The next three are turned by 60 degrees and cover the gaps.
void BranchletGrower::threeScales(const Twig& twig) {
  const int sites = int(max(1.0, rounded(twig.run * min(density_, 1.6) / size_)));
  for (int i = 0; i < sites; i++) {
    const V3 socket = twig.at((i + 0.35) / sites);
    for (int k = 0; k < 3; k++)
      blade(twig, socket, (i + k * 2) * PI / 3, 0.64 + rise_ * 0.59, size_ * (1 + jitter() * 0.09), twig.end);
  }
}

// Pairs of scales clasp the twig and overlap. The broad pair on its sides alternates with a shorter one on its faces.
void BranchletGrower::scalePairs(const Twig& twig) {
  const int sites = int(max(1.0, rounded(twig.run * min(density_, 1.6) / 0.0035)));
  for (int i = 0; i < sites; i++) {
    const V3 socket = twig.at((i + 0.35) / sites);
    const bool is_on_face = i % 2;
    const double tilt = (is_cypress_ ? 0.98 : is_on_face ? 1.07 : 0.8) + rise_ * 0.65;
    const double size = size_ * (is_on_face && !is_cypress_ ? 0.81 : 1);
    for (const double azimuth : {0.0, PI})
      blade(twig, socket, azimuth + (is_on_face ? PI / 2 : 0), tilt, size * (1 + jitter() * 0.09), twig.end);
  }
}

// The leaves of an umbrella pine radiate from the nodes of a shoot. The needles of cedars crowd on short spurs of old
// wood.
void BranchletGrower::rosettes(const Twig& twig, bool is_main) {
  int nodes = int(max(1.0, rounded(twig.run * 56 * min(1.65, density_))));
  if (is_whorl_) nodes = is_main ? int(twig.end == 1) : 2;
  for (int i = 0; i < nodes; i++) {
    V3 socket = twig.at(is_whorl_ ? 1 - (nodes - i - 1) * 0.56 : (i + 0.48 + 0.2 * jitter()) / nodes);
    const int count = is_whorl_ ? int(max(10.0, min(30.0, rounded(profile_.pairs.value_or(10) * 3.75 + 3 * jitter()))))
                                : 3 * int(profile_.tuft.value_or(6));
    const double roll = twig.angle + i * golden;
    const V3 centre =
        is_whorl_ ? twig.axis : (twig.side * cos(roll) + twig.face * sin(roll) + twig.axis * 0.62).normalized();
    if (is_larch_) {
      // The rosette sits on the tip of a woody spur that stays for years.
      const V3 peg = socket + centre * (0.0045 + 0.002 * random_());
      shoot_.stems.push_back({socket, peg, 0.0016});
      socket = peg;
    }
    const V3 u = centre.cross({0, 0, 1}).normalized(), v = u.cross(centre);
    for (int k = 0; k < count; k++) {
      const double theta = roll + (k + 0.19 * jitter()) * 2 * PI / count;
      const double lean = (is_whorl_ ? 0.23 : 0.46) + rise_ + 0.14 * jitter() + 0.25 * (k % 2);
      const V3 dir = (u * cos(theta) + v * sin(theta)) * cos(lean) + centre * sin(lean);
      ConiferShoot::Needle& needle =
          shoot_.needles.emplace_back(socket, socket + dir * (size_ * (0.73 + 0.35 * random_())));
      if (is_whorl_) needle.joint = socket.lerp(needle.b, 0.46) + twig.axis * (size_ * 0.09);
      needle.radius = width_;
      needle.light = 0.42 + 0.22 * dir.z + 0.24 * jitter();
    }
  }
}

// Single needles or blades along the twig.
void BranchletGrower::needles(const Twig& twig) {
  const double step =
      is_ranks_ ? 0.006 : is_ropes_ ? 0.0075 : is_awl_ ? 0.0033 : is_spur_ ? 0.008 : is_fir_ ? 0.00265 : width_ * 1.07;
  const int sites = int(max(1.0, rounded(twig.run * min(density_, 1.6) / step)));
  const bool is_juvenile = recipe_.habit == "sapling";
  for (int i = 0; i < sites; i++) {
    const double t = (i + 0.55 + 0.23 * jitter()) / sites, age = twig.age(t);
    if (age < (is_ranks_ ? 0.03 : 0.065) || (is_spur_ && age < 0.68)) continue;
    const V3 socket = twig.at(t);
    const double reach = size_ * (0.75 + 0.32 * random_()) * (1 - 0.18 * pow(age, 8));
    if (is_fir_) {
      // Flat blades twist into two uneven ranks and leave the pointed bud at the end free.
      const double bank = 0.15 + 0.52 * jitter() + 0.3 * age;
      blade(twig, socket, i % 2 ? PI - bank : bank, rise_ + 0.28 * age + 0.13 * jitter(), reach, age);
      // Shorter needles above them hide part of the twig.
      if (profile_.blunt && random_() < 0.47) {
        const double azimuth = PI / 2 + 0.66 * jitter();
        blade(twig, twig.at(t - 0.28 / sites), azimuth, rise_ + 0.47 + 0.19 * jitter(), reach * 0.7, age);
      }
    } else if (is_ranks_) {
      // The leaves of a grown Wollemi pine form two pairs of ranks in turn.
      const double bank = (!is_juvenile && i % 2 ? 0.83 : 0.09) + 0.13 * jitter();
      for (const double azimuth : {bank, PI - bank}) {
        const double tilt = 0.045 + rise_ + 0.25 * age + 0.057 * jitter();
        blade(twig, socket, azimuth, tilt, reach * (0.81 + 0.15 * sin(3.14 * age) + 0.055 * jitter()), age);
      }
    } else {
      const double sweep = is_sequoia_ ? 0.17 : is_awl_ ? 0.48 : is_spur_ ? 0.04 : 0.075;
      const double azimuth = twig.angle + i * golden + 0.12 * jitter();
      blade(twig, socket, azimuth, sweep + rise_ + 0.22 * age + 0.13 * jitter(), reach, age);
    }
  }
}

// --- Twigs --------------------------------------------------------------------

void BranchletGrower::twig(const V3& a, const V3& b, bool is_main, double start, double end) {
  Twig twig{.a = a, .b = b, .axis = (b - a).normalized(), .run = (b - a).length(), .start = start, .end = end,
            .angle = phase_ + start * 19};
  twig.side = twig.axis.cross({0, 0, 1}).normalized();
  twig.face = twig.side.cross(twig.axis);
  const double radius = (is_main ? 0.0037 : 0.0024) * (1 - 0.46 * end) * (is_fan_ ? 0.48 : 1) * girth_;
  const bool turns_green = is_fan_ || is_sequoia_ || (is_awl_ && profile_.scales) || girth_ < 1;
  const bool is_green = turns_green && (!is_main || end > 0.46);
  shoot_.stems.push_back({a, b, radius, is_green});
  if (end == 1 && (is_whorl_ || is_spur_ || is_fir_ || is_yew_)) shoot_.buds.push_back({b, twig.axis, radius * 1.6});
  if (is_feather_) return feather(twig);
  if (is_trimerous_) return threeScales(twig);
  if (is_fan_) return scalePairs(twig);
  if (is_whorl_ || is_spur_) rosettes(twig, is_main);
  if (!is_whorl_) needles(twig);
}

// A shoot of a Wollemi pine does not branch, nor does one of a bunya pine. One card holds three or five of them side by
// side, each with a curve of its own.
void BranchletGrower::sprays() {
  constexpr double rows[] = {-1, 0, 1, -0.45, 0.5};
  for (const double row : std::span(rows).first(is_ropes_ ? 5 : 3)) {
    V3 last;
    const double extent = row == 0 ? 1 : 0.67 + 0.19 * random_();
    const double spread = 0.64 + 0.08 * jitter(), pitch = 0.19 * jitter();
    for (int i = 1; i <= 4; i++) {
      const double t = i / 4.0;
      V3 node = leader(t);
      node.y *= extent;
      node.x += row * span_ * spread * t * (1.5 - 0.5 * t);
      node.z += span_ * t * (pitch - 0.37 * t);
      twig(last, node, row == 0, t - 0.25, t);
      last = node;
    }
  }
}

// The two short shoots of a dawn redwood share a node, but arch and hang each in its own way.
void BranchletGrower::pairedShoots(const V3& node, const V3& tip) {
  for (const int side : {-1, 1}) {
    V3 end = tip - node;
    end.x *= side * (0.91 + 0.15 * jitter());
    end.y *= 0.78 + 0.37 * jitter();
    end.z *= side;
    const double arch = span_ * (0.06 + 0.106 * random_());
    V3 last = node;
    for (int k = 1; k <= 4; k++) {
      const double at = k / 4.0;
      V3 point = node + end * at;
      point.y += arch * sin(PI * at);
      twig(last, point, false, (k - 1) / 4.0, at);
      last = point;
    }
  }
}

// The short twig `k` that leaves the side shoot between `node` and `tip`.
void BranchletGrower::fork(int k, const V3& from, const V3& node, const V3& tip, int flank) {
  V3 end = from.lerp(tip, is_fan_ ? 0.32 + 0.32 * random_() : 0.48 + 0.22 * random_());
  end.x += flank * (tip.y - node.y) * (0.135 + 0.08 * random_());
  end.y -= flank * (tip.x - node.x) * 0.16;
  end.z += (is_cypress_ ? 0.24 : is_fan_ ? 0.048 : 0.31) * span_ * jitter();
  const bool is_thick = is_sequoia_ || has_short_scales_;
  if (!is_thick && !is_fan_) return twig(from, end, false, 0, 1);
  // Sequoias, rimu and kahikatea have short, thick sprays. Scales divide once more within the spray: its tips end in
  // short fingers, by which the fan can still be read from afar. Both leave from points on the twig, so that nothing
  // comes loose.
  V3 base = from;
  const int fingers = is_thick || k < 4 ? 3 : 2;
  for (int m = 0; m < fingers; m++) {
    const int sign = m % 2 ? 1 : -1;
    V3 socket, finger;
    if (is_thick) {
      socket = from.lerp(end, 0.21 + 0.24 * m);
      finger = socket.lerp(end, 0.62);
      finger.x += sign * (0.024 + random_() * 0.035);
      finger.y += 0.016 + random_() * 0.037;
      finger.z += 0.031 * jitter();
    } else {
      socket = from.lerp(end, 0.2 + 0.21 * m + 0.04 * jitter());
      finger = socket.lerp(end, 0.49 + 0.31 * random_());
      const double spread = -sign * (0.15 + 0.075 * random_());
      finger.x += (end.y - from.y) * spread;
      finger.y -= (end.x - from.x) * spread;
      finger.z += span_ * 0.036 * jitter();
    }
    twig(base, socket, false, 0, 0.5);
    twig(socket, finger, false, 0, 1);
    base = socket;
  }
  twig(base, end, false, 0.5, 1);
}

void BranchletGrower::sideShoot(int i, const V3& node, double t) {
  const int sign = (i + tile_) % 2 ? -1 : 1;
  const double sideways = max(span_ * 0.12, span_ * 0.93 - size_ * (is_whorl_ ? 0.88 : 0.75));
  V3 tip;
  tip.x = node.x * 0.62 + sign * sideways * (0.74 + 0.24 * random_()) * (1 - 0.31 * t * t);
  tip.y = node.y + (peak_ - node.y) * ((is_cypress_ ? 0.42 : 0.25) + 0.32 * random_());
  tip.z = node.z + span_ * (is_fan_ ? 0.09 * jitter() - 0.14 : 0.36 * jitter() + 0.08);
  // The scales of a cypress wrap a round spray, so its side shoots leave the plane in turn. Redcedar keeps a flat fan.
  if (is_cypress_) tip.z += (i % 3 - 1) * 0.56 * span_;
  if (is_opposite_) return pairedShoots(node, tip);
  const int twigs = is_whorl_     ? 0
                    : is_feather_ ? is_coastal_ ? 2 : 1
                    : is_fan_     ? 6
                    : is_awl_     ? 4
                    : is_fir_     ? 2
                    : is_spur_    ? size_ < 0.03 ? 3 : 2
                                  : 3;
  // The side shoot is split where a twig leaves it, so that they stay together at every size.
  V3 last = node;
  double from = 0;
  for (int k = 0; k <= twigs; k++) {
    const double at = k == twigs ? 1 : 0.22 + 0.59 * (k + 0.35 + 0.14 * jitter()) / twigs;
    const V3 point = at == 1 ? tip : node.lerp(tip, at);
    twig(last, point, false, from, at);
    if (at < 1) fork(k, point, node, tip, sign * (k % 2 ? 1 : -1));
    last = point;
    from = at;
  }
}

// --- The shoot ----------------------------------------------------------------

void BranchletGrower::fit() {
  double x = 0, y = 0;
  const auto cover = [&](const auto&... points) { ((x = max(x, abs(points.x)), y = max(y, points.y)), ...); };
  for (const auto& stem : shoot_.stems) cover(stem.a, stem.b);
  for (const auto& needle : shoot_.needles) cover(needle.a, needle.b, needle.joint);
  const double sx = min(1.0, span_ * 0.953 / x), sy = min(1.0, kind_.length * 0.98 / y);
  const auto scale = [&](auto&... points) {
    ((points.x *= sx, points.y = max(0.002 * kind_.length, points.y * sy)), ...);
  };
  for (auto& stem : shoot_.stems) {
    const bool is_first = stem.a.lengthSq() == 0;
    scale(stem.a, stem.b);
    if (is_first) stem.a.y = 0;
  }
  for (auto& bud : shoot_.buds) scale(bud.base);
  for (auto& needle : shoot_.needles) scale(needle.a, needle.b, needle.joint);
}

ConiferShoot BranchletGrower::grow() {
  shoot_.length = kind_.length;
  shoot_.span = span_;
  shoot_.has_joints = shoot_.is_flat = !is_spur_;
  if (is_ranks_ || is_ropes_) sprays();
  else {
    int count = is_cypress_ && recipe_.scale_rows ? int(*recipe_.scale_rows) : kind_.forks;
    if (is_opposite_) count = kind_.forks / 2;
    else if (count) count += int(random_() * 2);
    V3 last;
    double start = 0;
    for (int i = 0; i <= count; i++) {
      const double t = i == count ? 1 : 0.1 + 0.72 * (i + 0.42 + 0.17 * jitter()) / count;
      const V3 node = leader(t);
      twig(last, node, true, start, t);
      last = node;
      start = t;
      if (i < count) sideShoot(i, node, t);
    }
  }
  fit();
  // Whole pairs and whorls stay together.
  const size_t size = is_trimerous_ ? 3 : is_fan_ || is_opposite_ ? 2 : 1;
  shoot_.thin((is_spur_ ? 12000 : is_trimerous_ ? 4299 : 4300) / size, size);
  shoot_.needle_scale = shootLength(recipe_.height, recipe_.leaf_size, kind_) / kind_.length;
  return std::move(shoot_);
}

}  // namespace

ConiferShoot branchletShoot(const Recipe& recipe, const LeafProfile& profile, int tile) {
  return BranchletGrower(recipe, profile, tile).grow();
}

}  // namespace treegen
