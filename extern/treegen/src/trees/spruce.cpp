// The shoots of spruces: single needles all around the twigs. Ported from spruce.js.
#include "conifer.hpp"

namespace treegen {

using std::cos, std::max, std::min, std::pow, std::sin;

namespace {

class SpruceGrower {
 public:
  SpruceGrower(const Recipe& recipe, const LeafProfile& profile, int tile)
      : recipe_(recipe), profile_(profile), kind_(*profile.spruce), tile_(tile),
        random_(recipe.seed + 7381 + 7607 * tile) {}
  ConiferShoot grow();

 private:
  double jitter() { return random_() * 2 - 1; }
  // `order` is 0 for the stem, 1 for its side shoots and 2 for theirs. `fresh` grows towards the tip of the shoot.
  void twig(const V3& a, const V3& b, int order, double fresh, bool is_tip);
  void sideShoot(int i, const V3& origin, double f);

  const Recipe& recipe_;
  const LeafProfile& profile_;
  const SpruceShoot& kind_;
  const int tile_;
  Random random_;
  ConiferShoot shoot_;
  const double pairs_ = profile_.pairs.value_or(14);
  const int cluster_ = int(profile_.tuft.value_or(1));
  const bool is_short_ = kind_.max <= 8;
  const bool is_thick_ = kind_.max >= 24;
  const double reach_ = min(0.23 * kind_.length, kind_.max / 1000);  // of the longest needles
  const double leader_ = kind_.length * 0.955 - reach_;              // the length of the stem
};

void SpruceGrower::twig(const V3& a, const V3& b, int order, double fresh, bool is_tip) {
  const double size = (b - a).length();
  const V3 dir = (b - a).normalized();
  const V3 side = dir.cross({0, 0, 1}).normalized(), face = side.cross(dir);
  // The brown twigs of spruces with short needles barely show between them.
  shoot_.stems.push_back({a, b, order == 0 ? 0.0032 - 0.0019 * fresh : order == 1 ? 0.0017 : 0.001,
                          order > 0 && kind_.max <= 15});
  if (is_tip) shoot_.buds.push_back({b, dir, order == 2 ? 0.0014 : 0.0021});
  // Every needle has a place of its own. They spiral down each twig.
  const double density = (1 + pairs_ * 0.02) * (order == 0 ? 0.54 : 1);
  const int sites = int(max(2.0, rounded(size * density / ((is_short_ ? 0.001 : 0.00145) * cluster_))));
  const double phase = random_() * 6.28;
  for (int i = 0; i < sites; i++) {
    const double t = (i + 0.5 + 0.29 * jitter()) / sites;
    const V3 base = a + dir * (size * t);
    for (int k = 0; k < cluster_; k++) {
      const double turn = phase + i * 2.39996 + 0.27 * jitter() + k * 6.283 / cluster_;
      const double slope = max(0.04, min(1.28, *profile_.rise * 1.46 + 0.26 * jitter() + 0.52 * pow(t, 5)));
      const V3 axis =
          (side * cos(turn) + face * (sin(turn) * kind_.depth)).normalized() * cos(slope) + dir * sin(slope);
      const double length = kind_.min + (kind_.max - kind_.min) * (0.15 + 0.7 * random_() + 0.15 * sin(3.14 * t));
      const double light = 0.05 + 0.37 * fresh + 0.18 * t + 0.34 * jitter() + axis.z * 0.24;
      shoot_.needles.push_back({.a = base, .b = base + axis * (length * 0.001), .light = light});
    }
  }
}

void SpruceGrower::sideShoot(int i, const V3& origin, double f) {
  const double span = shoot_.span;
  const int sign = (i + tile_) % 2 ? 1 : -1;
  const double wide = (span * 0.91 - sign * origin.x) * (1 - 0.68 * f * f);
  const double dx = sign * max(span * 0.1, wide - reach_ * 0.74) * (0.62 + 0.38 * random_());
  const double dy = min(leader_ * (1 - f) * 0.85, span * (kind_.sweep + 0.31 + 0.62 * random_()));
  const double dz = span * (0.44 * jitter() + 0.13);
  const V3 end = origin + V3{dx, dy, dz};
  const int forks = (kind_.max < 18 ? 2 : 1) + int(random_() * (is_thick_ ? 2 : 3));
  V3 last = origin;
  for (int j = 0; j <= forks; j++) {
    const double u = j == forks ? 1 : (j + 0.6 + 0.22 * jitter()) / (forks + 0.5);
    V3 knot = origin.lerp(end, u);
    knot.x += sin(u * PI) * dx * 0.12;
    knot.y -= sin(u * PI) * dy * 0.13;
    twig(last, knot, 1, u * 0.7 + f * 0.3, j == forks);
    last = knot;
    if (j == forks) break;
    const int side = j % 2 ? 1 : -1;
    V3 branch{dx * 0.24 - side * sign * dy * 0.32, dy * 0.28 + side * sign * dx * 0.38, span * 0.32 * jitter()};
    branch = branch * (0.36 + 0.61 * random_()) + knot;
    const double limit = max(span * 0.4, min(span * 0.84, span * 0.96 - reach_));
    branch.x = max(-limit, min(limit, branch.x));
    branch.y = min(leader_, branch.y);
    twig(knot, branch, 2, 0.65 + 0.35 * f, true);
  }
}

ConiferShoot SpruceGrower::grow() {
  const double length = shoot_.length = kind_.length;
  const double span = shoot_.span = length * *profile_.width * kind_.aspect;
  // Long needles need more room between the side shoots. Short ones leave space for younger forks.
  const double frequency = is_short_ ? 0.95 : min(0.64, max(0.21, 0.54 * length / (kind_.max / 1000) / 32));
  const int count = int(max(5.0, min(19.0, rounded(pairs_ * (frequency + 0.15 * random_())))));
  const double lean = span * (jitter() * 0.19 + profile_.bend.value_or(0));
  const double curve = span * (0.065 + random_() * 0.14) * (tile_ % 2 ? 1 : -1);
  // Side shoots alternate, and their small forks fill the space between two years of growth, so that neither side
  // mirrors the other.
  V3 last;
  for (int i = 0; i <= count; i++) {
    const double f = i == count ? 1 : 0.065 + 0.81 * (i + 0.39 + jitter() * 0.32) / count;
    const V3 origin{lean * f + curve * sin(3.14 * f), leader_ * f, span * 0.14 * f * f};
    twig(last, origin, 0, f, i == count);
    last = origin;
    if (i < count) sideShoot(i, origin, f);
  }
  shoot_.thin(12000);
  shoot_.needle_scale = shootLength(recipe_.height, recipe_.leaf_size, kind_) / length;
  return std::move(shoot_);
}

}  // namespace

ConiferShoot spruceShoot(const Recipe& recipe, const LeafProfile& profile, int tile) {
  return SpruceGrower(recipe, profile, tile).grow();
}

}  // namespace treegen
