// The shoots of pines: needles in bundles. Ported from pine.js.
#include "conifer.hpp"

namespace treegen {

using std::abs, std::cos, std::max, std::min, std::pow, std::sin;

namespace {

// The buds at the end of each year grow into stems. Bundles spiral around the new wood, and all needles of one come
// out of a single socket.
class PineGrower {
 public:
  PineGrower(const Recipe& recipe, const LeafProfile& profile, int tile)
      : recipe_(recipe), profile_(profile), kind_(*profile.pine), tile_(tile),
        random_(recipe.seed + 5197 + 31583 * tile) {}
  ConiferShoot grow();

 private:
  // The directions along a stem and across it.
  struct Axes {
    V3 dir, side, front;
  };
  double jitter() { return 2 * random_() - 1; }
  V3 leader(double t) const;
  Axes stem(const V3& a, const V3& b, double radius, bool has_bud);
  // `slope` is the angle between a bundle and the plane across its twig.
  void bundle(const V3& base, const Axes& axes, double azimuth, double slope, double splay, double size, double light);
  void brush(const V3& a, const V3& b, double start, bool is_last);
  void tuft(const V3& a, const V3& b, const Axes& axes, double size);
  void foxtail();
  void branchlet();
  // Makes even a very narrow picture hold it without cutting needles in half.
  void fit();

  const Recipe& recipe_;
  const LeafProfile& profile_;
  const PineShoot& kind_;
  const int tile_;
  Random random_;
  ConiferShoot shoot_;
  const double needle_ = kind_.needle, length_ = kind_.length, rise_ = profile_.rise.value_or(0.37);
  const double span_ = length_ * *profile_.width * kind_.aspect;
  const int tuft_ = int(profile_.tuft.value_or(1));
  const double fullness_ = 0.52 + 0.059 * profile_.pairs.value_or(7);
  const double tip_ = length_ * 0.965 - needle_ * (kind_.is_foxtail ? 1.07 : 1);
  // The first two random numbers are drawn here, in this order.
  const double lean_ = span_ * (profile_.bend.value_or(0) + 0.19 * jitter());
  const double phase_ = random_() * PI * 2;
  int needles_ = 0;  // of a tuft, in bundles
};

V3 PineGrower::leader(double t) const {
  return {lean_ * t + 0.085 * span_ * sin(PI * t), tip_ * t, span_ * 0.16 * t * t};
}

PineGrower::Axes PineGrower::stem(const V3& a, const V3& b, double radius, bool has_bud) {
  shoot_.stems.push_back({a, b, radius});
  const V3 dir = (b - a).normalized();
  if (has_bud) shoot_.buds.push_back({b, dir, radius * 1.38});
  const V3 side = dir.cross({0, 0, 1}).normalized();
  return {dir, side, side.cross(dir)};
}

void PineGrower::bundle(const V3& base, const Axes& axes, double azimuth, double slope, double splay, double size,
                        double light) {
  const double sag = kind_.weep;
  for (int k = 0; k < tuft_; k++) {
    const double angle = (k + 0.25 * jitter()) * 2 * PI / tuft_;
    const double theta = azimuth + cos(angle) * splay, rise = slope + sin(angle) * splay * 0.69;
    const V3 d = (axes.side * cos(theta) + axes.front * sin(theta)) * cos(rise) + axes.dir * sin(rise);
    ConiferShoot::Needle needle{.a = base, .b = base + d * (size * (0.92 + 0.13 * random_()))};
    if (shoot_.has_joints) {
      // A limp needle first points along the shoot, then bends out and down.
      needle.joint = base.lerp(needle.b, 0.5) + axes.dir * (size * 0.1 * sag);
      needle.joint.z += size * 0.12 * sag;
      needle.b.z -= size * 0.4 * sag;
    }
    needle.b.y = max(0.018 * length_, needle.b.y);
    needle.light = light + 0.24 * d.z + 0.29 * jitter();
    shoot_.needles.push_back(needle);
  }
}

// --- Bristlecones ---------------------------------------------------------------

// Their short needles stay for years and make a dense brush.
void PineGrower::brush(const V3& a, const V3& b, double start, bool is_last) {
  const Axes axes = stem(a, b, min(0.005, length_ * 0.011) * (start ? 0.8 : 1), is_last);
  const int sites = int(max(1.0, rounded(a.distanceTo(b) * fullness_ * 3400 / tuft_)));
  const double turn = random_() * 2 * PI;
  for (int i = 0; i < sites; i++) {
    const double t = (i + 0.5 + 0.35 * jitter()) / sites, age = start + (1 - start) * t;
    if (age < 0.05) continue;
    const double slope = rise_ * 0.92 + 0.31 * age + (is_last ? 0.44 * pow(t, 4) : 0) + 0.2 * jitter();
    const double azimuth = turn + i * 2.39996 + 0.21 * jitter();
    const double splay = 0.31 + 0.19 * random_();
    const double size = needle_ * (0.72 + 0.36 * random_()) * (is_last ? 1 - 0.13 * pow(t, 7) : 1);
    bundle(a.lerp(b, t), axes, azimuth, min(1.44, max(0.1, slope)), splay, size, 0.08 + 0.52 * age);
  }
}

// Side brushes leave the older wood and curve up beside the leading shoot.
void PineGrower::foxtail() {
  constexpr int count = 4;
  V3 origin;
  for (int i = 0; i <= count; i++) {
    const double t = i == count ? 1 : 0.14 + 0.62 * (i + 0.3 * random_()) / count;
    const V3 node = leader(t);
    brush(origin, node, t * 0.7, i == count);
    if (i < count) {
      const int sign = (i + tile_) % 2 ? -1 : 1;
      const double run = tip_ * (0.34 + 0.16 * random_()) * (1.1 - 0.45 * t);
      const double out = sign * min(run * 0.72, span_ * 0.96 - needle_ - sign * node.x);
      const V3 joint = node + V3{out * 0.6, run * 0.34, span_ * 0.2 * jitter()};
      const V3 end = node + V3{out, min(run * 0.92, tip_ - node.y), joint.z * 0.6};
      brush(node, joint, 0.25, false);
      brush(joint, end, 0.6, true);
    }
    origin = node;
  }
}

// --- All other pines ------------------------------------------------------------

void PineGrower::tuft(const V3& a, const V3& b, const Axes& axes, double size) {
  const double run = min(a.distanceTo(b) * 0.8, size * 0.5), turn = random_() * 2 * PI;
  for (int i = 0; i < needles_; i++) {
    const double t = (i + 0.5 + 0.35 * jitter()) / needles_;
    // The oldest needles bend back past the horizontal.
    const double slope = -0.2 + (0.75 + 0.55 * rise_) * pow(t, 0.85) + 0.42 * pow(t, 5) + 0.7 * kind_.weep +
                         0.13 * jitter();
    const double azimuth = turn + i * 2.39996 + 0.3 * jitter();
    const double splay = 0.035 + 0.05 * random_();
    const double length = size * (0.8 + 0.2 * random_());
    bundle(b + axes.dir * (-run * (1 - t)), axes, azimuth, min(1.5, slope), splay, length, 0.16 + 0.42 * t);
  }
}

// Needles last two or three years. The older wood is bare, so a branchlet ends in one round tuft with straight needles
// all around the bud.
void PineGrower::branchlet() {
  const double ratio = needle_ / length_, radius = min(0.005, length_ * 0.011);
  const int laterals = ratio > 0.3 ? profile_.tipSpray ? 0 : 2 : ratio > 0.2 ? 3 : 4;
  needles_ = int(rounded(68 * fullness_ / (1 + 0.22 * laterals)));
  V3 origin;
  for (int i = 0; i <= laterals; i++) {
    const bool is_last = i == laterals;
    const double t = is_last ? 1 : 0.16 + 0.5 * (i + 0.4 + 0.15 * jitter()) / laterals;
    const V3 node = leader(t);
    const Axes axes = stem(origin, node, radius * (1 - 0.4 * t), is_last);
    if (is_last) {
      tuft(origin, node, axes, needle_);
    } else {
      const double size = needle_ * (0.82 + 0.12 * random_());
      const int sign = (i + tile_) % 2 ? -1 : 1;
      const double across = max(span_ * 0.3, span_ * 0.97 - size);
      V3 b;
      b.x = node.x * 0.5 + sign * across * (0.86 + 0.14 * random_());
      b.y = min(tip_, node.y + across * (0.45 + 0.4 * random_()));
      b.z = node.z + span_ * 0.34 * sin(phase_ + 2.4 * i);
      tuft(node, b, stem(node, b, radius * 0.57, true), size);
    }
    origin = node;
  }
}

// --- The shoot ------------------------------------------------------------------

void PineGrower::fit() {
  double x = span_ * 0.96, y = length_ * 0.99;
  const auto cover = [&](const V3& v) {
    x = max(x, abs(v.x));
    y = max(y, v.y);
  };
  for (const auto& needle : shoot_.needles) {
    cover(needle.b);
    cover(needle.joint);
  }
  const double sx = span_ * 0.96 / x, sy = length_ * 0.99 / y;
  if (sx >= 1 && sy >= 1) return;
  const auto scale = [&](auto&... points) { ((points.x *= sx, points.y *= sy), ...); };
  for (auto& stem : shoot_.stems) scale(stem.a, stem.b);
  for (auto& bud : shoot_.buds) scale(bud.base);
  for (auto& needle : shoot_.needles) scale(needle.a, needle.b, needle.joint);
}

ConiferShoot PineGrower::grow() {
  shoot_.length = length_;
  shoot_.span = span_;
  shoot_.has_joints = !kind_.is_foxtail && kind_.weep > 0;
  if (kind_.is_foxtail) foxtail();
  else branchlet();
  fit();
  shoot_.thin(size_t(shoot_.has_joints ? 4200 : 12000) / size_t(tuft_), size_t(tuft_));
  shoot_.needle_scale = shootLength(recipe_.height, recipe_.leaf_size, kind_) / length_;
  return std::move(shoot_);
}

}  // namespace

ConiferShoot pineShoot(const Recipe& recipe, const LeafProfile& profile, int tile) {
  return PineGrower(recipe, profile, tile).grow();
}

}  // namespace treegen
