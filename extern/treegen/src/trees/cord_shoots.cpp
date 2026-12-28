// The shoots of three conifers of New Zealand whose tiny scales clothe long cords: the whipcords of silver pine, and
// the flat, twice-divided fronds of kawaka and pāhautea. Ported from `cordShoot` and `fernShoot` in giants-models.js.
#include "conifer.hpp"

namespace treegen {

using std::cos, std::max, std::min, std::pow, std::sin;

namespace {

class CordGrower {
 public:
  CordGrower(const Recipe& recipe, const LeafProfile& profile, int tile)
      : kind_(*profile.branchlet), tile_(tile), random_(recipe.seed + 9901 + 7297 * tile) {
    shoot_.length = kind_.length;
    shoot_.span = span_ = *profile.width * kind_.aspect * kind_.length;
    shoot_.has_joints = shoot_.is_flat = true;
    shoot_.needle_scale = shootLength(recipe.height, recipe.leaf_size, kind_) / kind_.length;
  }
  ConiferShoot whipcords();
  ConiferShoot frond();

 private:
  double jitter() { return 2 * random_() - 1; }
  void whipcord(V3 a, double heading, double reach, int order);
  V3 leader(double t) const;
  void comb(const V3& a, const V3& b, double radius, double age);

  const Branchlet& kind_;
  const CordPlan& plan_ = kind_.cords;
  const int tile_;
  Random random_;
  ConiferShoot shoot_;
  double span_ = 0, bow_ = 0;
};

// They fork a few times at a narrow angle, and most of the card stays empty.
void CordGrower::whipcord(V3 a, double heading, double reach, int order) {
  const int parts = order == 0 ? kind_.forks + 1 : order == 1 ? 3 : 1;
  const double size = kind_.size;
  for (int k = 0; k < parts; k++) {
    const double run = reach / parts * (0.9 + 0.2 * random_());
    V3 b = a + V3{run * sin(heading), run * cos(heading), run * (0.22 * jitter() - 0.06)};
    b.x = max(-0.95 * span_, min(0.95 * span_, b.x));
    b.y = max(0.0, min(0.98 * kind_.length, b.y));
    const double length = (b - a).length();
    if (length < 0.004) return;
    const V3 axis = (b - a) * (1 / length);
    const bool is_young = order > 0 || k > 0;
    shoot_.stems.push_back({a, b, 0.0019 - 0.0003 * order, is_young});
    const V3 flank = V3{axis.y, -axis.x, 0}.normalized(), face = flank.cross(axis);
    // The tiny scales are pressed to the cord.
    const int pairs = is_young ? int(max(1.0, rounded(length / (size * 1.25)))) : 0;
    for (int i = 0; i < pairs; i++) {
      const V3 root = a.lerp(b, (i + 0.3) / pairs), &out = i % 2 ? face : flank;
      for (const int side : {-1, 1}) {
        const V3 tip = root + axis * (size * 0.95) + out * (side * size * 0.42);
        shoot_.needles.push_back({.a = root,
                                  .b = tip,
                                  .joint = root.lerp(tip, 0.5) + out * (side * size * 0.14),
                                  .light = 0.32 + 0.16 * order + 0.22 * random_(),
                                  .radius = kind_.width});
      }
    }
    a = b;
    if (order < 2 && k < parts - 1) {
      const int side = (k + tile_) % 2 ? -1 : 1;
      const double angle = heading + side * (0.52 + 0.14 * jitter());
      whipcord(b, angle, (reach - reach / parts * (k + 1)) * (order ? 0.8 : 0.88), order + 1);
      heading -= side * 0.1;
    }
    heading += 0.07 * jitter() - 0.12 * heading;
  }
}

ConiferShoot CordGrower::whipcords() {
  whipcord({}, 0.05 * jitter(), 0.97 * kind_.length, 0);
  return std::move(shoot_);
}

V3 CordGrower::leader(double t) const {
  return {span_ * bow_ * sin(PI * t), kind_.length * 0.975 * t, -0.2 * span_ * t * t};
}

void CordGrower::comb(const V3& a, const V3& b, double radius, double age) {
  const double run = (b - a).length();
  const V3 axis = (b - a) * (1 / run), flank = V3{axis.y, -axis.x, 0}.normalized(), face = flank.cross(axis);
  shoot_.stems.push_back({a, b, radius, true});
  const int count = int(max(1.0, rounded(run / (plan_.gap / 1000))));
  for (int i = 0; i < count; i++) {
    const double t = (i + 0.4) / count;
    const V3 root = a.lerp(b, t);
    const double reach = kind_.size * (1 - 0.3 * pow(t, 4)) * (0.95 + 0.1 * random_());
    // Squared cords turn every second pair to the two faces.
    const bool is_on_face = plan_.square && i % 2;
    for (const int side : {-1, 1}) {
      const V3 tip = root + ((is_on_face ? face : flank) * (side * cos(plan_.tilt)) + axis * sin(plan_.tilt)) * reach;
      shoot_.needles.push_back({.a = root,
                                .b = tip,
                                .joint = root.lerp(tip, 0.5) + axis * (-0.06 * reach),
                                .light = 0.3 + 0.4 * age * t + 0.2 * random_() + (is_on_face ? 0.12 * side : 0),
                                .radius = kind_.width});
    }
  }
}

// Side shoots alternate at even distances along one leader, and carry a comb of short cords in one plane.
ConiferShoot CordGrower::frond() {
  const double length = kind_.length;
  bow_ = 0.06 * jitter();
  V3 last;
  const int count = 2 * kind_.forks;
  for (int i = 0; i < count; i++) {
    const double t = 0.05 + 0.87 * (i + 0.5) / count;
    const V3 node = leader(t);
    shoot_.stems.push_back({last, node, 0.0021 * (1.15 - t), t > 0.45});
    last = node;
    const int side = (i + tile_) % 2 ? -1 : 1;
    // The outline is a long triangle, narrow again right at its foot.
    const double reach = span_ * 0.98 * pow(1 - t, 0.72) * min(1.0, 0.62 + 2.6 * t) * (0.9 + 0.16 * random_());
    const double lean = plan_.angle * (1.06 - 0.32 * t) + 0.08 * jitter();
    V3 tip = node + V3{side * reach * sin(lean) * 1.02, reach * cos(lean) * 1.15, (0.1 * jitter() - 0.12) * reach};
    tip.y = min(tip.y, length * 0.965);
    const double run = (tip - node).length();
    const V3 axis = (tip - node) * (1 / run), flank = V3{axis.y, -axis.x, 0}.normalized();
    const int pairs = int(max(1.0, rounded(plan_.fingers * (run / (span_ * 1.1)))));
    V3 from = node;
    for (int k = 0; k < pairs; k++) {
      const double u = 0.12 + 0.78 * (k + 0.5) / pairs;
      const V3 joint = node.lerp(tip, u);
      comb(from, joint, 0.0011, 0.5);
      from = joint;
      const double size = run * (plan_.square ? 0.36 : 0.27) * pow(1 - u, 0.55) * min(1.0, 0.7 + u);
      for (const int hand : {-1, 1}) {
        V3 end = joint + flank * (hand * size * sin(plan_.angle * 0.92)) + axis * (size * cos(plan_.angle * 0.92));
        end.z += 0.05 * size * jitter();
        comb(joint, end, 0.00075, 0.9);
      }
    }
    comb(from, tip, 0.0008, 1);
  }
  comb(last, leader(1), 0.001, 1);
  const auto hold = [&](auto&... points) {
    ((points.x = max(-0.985 * span_, min(0.985 * span_, points.x)), points.y = max(0.0, min(0.99 * length, points.y))),
     ...);
  };
  for (auto& stem : shoot_.stems) hold(stem.a, stem.b);
  for (auto& needle : shoot_.needles) hold(needle.a, needle.b, needle.joint);
  shoot_.thin(2000, 2);  // whole pairs, so that both sides of a cord stay clothed
  return std::move(shoot_);
}

}  // namespace

ConiferShoot cordShoot(const Recipe& recipe, const LeafProfile& profile, int tile) {
  CordGrower grower(recipe, profile, tile);
  return profile.branchlet->cords.plan == "cord" ? grower.whipcords() : grower.frond();
}

}  // namespace treegen
