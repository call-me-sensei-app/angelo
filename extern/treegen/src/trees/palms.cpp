// Palms, two tree ferns and the traveller's tree: one large leaf for every branch. Ported from grow.js and
// plants/fronds.js.
#include <algorithm>

#include "../plants/surfaces.hpp"
#include "crowns.hpp"

namespace treegen {

namespace {

// Two ranks of long stalks that open like a fan. Their blades are torn into strips.
void growTravellerLeaf(Grower& grow, const Limb& trunk, int i, double u) {
  const Recipe& p = grow.p;
  const double sign = i % 2 == 0 ? 1 : -1;
  const double angle = sign * (0.025 + 1.41 * u + 0.043 * grow.r());
  const Node base = trunk.at(0.992 - 0.083 * u);
  const V3 dir = V3{std::sin(angle), std::cos(angle), grow.r() * 0.14}.normalized();
  const double length = p.height * (0.359 - 0.147 * u + 0.019 * grow.r()) * p.spread / 0.568;
  // Broad sheaths clasp the stem and narrow into a stalk, which runs on as the midrib.
  const V3 tip = grow.wood.limb(base, dir * length, p.radius * (0.47 - 0.12 * u), 10, 7, 1, 0.041, 0.2).end();
  const double bend = angle + sign * (u * p.droop + 0.15 * grow.r());
  const V3 blade = V3{std::sin(bend), std::cos(bend), grow.r() * 0.21}.normalized();
  const V3 side = V3{std::cos(bend), -std::sin(bend), 0.85 * grow.r()}.normalized();
  if (i >= rounded(p.branches * std::min(1.0, p.density / 1.45))) return;
  const double size = grow.leaves.scale * p.leaf_size * (10.54 - 2.56 * u + 1.18 * grow.j());
  grow.leaves.blade(tip, blade, side, size, base, 1.06 + 0.18 * grow.j());
}

// Old fans hang below the young ones until somebody prunes the tree.
void growFan(Grower& grow, const std::vector<Limb>& leaders, int i, double a, double u) {
  const Recipe& p = grow.p;
  const Kind& kind = grow.kind;
  const bool is_doum = kind.doum;
  const double sample = std::fmod(i * 0.754877666, 1);
  const double skirt = kind.washingtonia ? 0.302 : kind.windmill ? 0.129 : is_doum ? 0.217 : 0;
  const bool is_dry = u < skirt && p.habit != "pruned";
  const double rank = std::max(0.0, (u - skirt) / (1 - skirt));
  const Node start = leaders[size_t(i) % leaders.size()].at((is_doum ? 0.91 : 0.951) + (is_doum ? 0.089 : 0.048) * u);
  const double tilt = is_dry ? -1.35 + 0.65 * u / skirt + 0.087 * grow.r()
                             : (is_doum ? -1.12 : -0.81) + (is_doum ? 2.61 : 2.19) * rank + 0.53 * (p.lift - 0.52) -
                                   0.44 * (p.droop - 0.26) + 0.154 * grow.r();
  const V3 direction = radial(a) * std::cos(tilt) + up * std::sin(tilt);
  const V3 stalk = direction * (p.height * p.spread * (0.326 + 0.132 * grow.wood.random()) * (is_doum ? 0.46 : 1));
  const V3 tip = grow.wood.limb(start, stalk, p.radius * (is_doum ? 0.094 : 0.126), 9, 6, 1, is_dry ? -0.028 : 0.086, 0.44).end();
  if (sample >= p.density / 1.8) return;
  V3 side = radial(a + PI / 2).turned(direction, 0.65 * grow.j());
  const V3 dir = (direction + up * (is_dry ? -0.212 : 0.36 + 0.17 * rank - p.droop * 0.35)).normalized();
  side = (side + dir * -side.dot(dir)).normalized();
  const double size = grow.leaves.scale * p.leaf_size * (is_doum ? 7.56 : 7.73) * (1 + 0.11 * grow.j());
  if (grow.leaves.has_curved_fans) grow.leaves.fan(tip, dir, side, size, 0.86 + rank * 0.32, is_dry);
  else grow.leaves.blade(tip, dir, side, size, start, 0.84 + 0.31 * rank);
}

// The youngest leaves stand up in the middle, older ones arch out and carry two ranks of hanging leaflets.
void growWaxFrond(Grower& grow, const Limb& trunk, double a, double u) {
  const Recipe& p = grow.p;
  const Node origin = trunk.at(0.976 + 0.024 * u);
  const double elevation = (u - 0.38) * 2.25 + (p.lift - 0.5) * 0.9 + grow.r() * 0.12;
  const double reach = p.height * p.spread * (1.02 + 0.08 * grow.r() - 0.18 * u);
  V3 step = radial(a) * (reach * std::cos(elevation));
  step.y = reach * std::sin(elevation);
  const Limb rachis = grow.wood.limb(origin, step, p.radius * 0.24, 22, 7, 1, (0.1 + 0.32 * p.droop) * (1 - 0.75 * u));
  const int pairs = int(rounded(p.density * (42 + 3 * p.forks)));
  for (int m = 0; m < pairs; m++)
    for (const int side : {-1, 1}) {
      const double t = 0.105 + 0.89 * (m + grow.leaves.random()) / pairs;
      const V3 dir = (radial(a + side * (1.49 - 0.91 * t)) + up * (u * 1.1 - 1.72 * p.droop - t * 0.3 + grow.j() * 0.19)).normalized();
      const double length = grow.leaves.scale * p.leaf_size * (0.63 + 2.67 * std::pow(std::sin(PI * t), 0.63)) * (1 + grow.j() * 0.13);
      grow.leaves.blade(rachis.at(t), dir, radial(a) + up * 0.19, length, origin, 0.77 + 0.35 * u);
    }
}

// Leaflets follow the bend of the midrib and stand on it at an angle that depends on the species.
void growFeather(Grower& grow, const Node& origin, double a, double u) {
  const Recipe& p = grow.p;
  const Row& form = *grow.kind.feather;
  const bool is_fern = grow.kind.fern;
  const double low = form.number("low"), high = form.number("high"), first = form.number("start");
  const double pitch_of = form.number("pitch"), scatter = form.number("scatter");
  const V3 horizontal = radial(a), lateral{-horizontal.z, 0, horizontal.x};
  const double pitch = low + (high - low) * u + 0.72 * (p.lift - 0.54) - 0.42 * (p.droop - 0.41) + 0.124 * grow.r();
  const double span = p.height * p.spread * (1.02 - 0.29 * u * u * u) * (1 + 0.086 * grow.r());
  const V3 step = horizontal * (span * std::cos(pitch)) + up * (span * std::sin(pitch));
  const double arch = form.number("arch") * (0.69 + 0.76 * p.droop) * (1 - 0.82 * u * u);
  const Limb line = grow.wood.limb(origin, step, p.radius * form.number("stalk"), 22, 7, 1, arch, 0.055);
  const int count = int(rounded(p.density * (is_fern ? 12 + p.forks : 41 + 2 * p.forks)));
  for (int m = 0; m < count; m++) {
    const double h = (m + 0.5) / count;
    for (const int side : {-1, 1}) {
      const double t = first + (0.992 - first) * (h + 0.14 * (side + grow.j()) / count);
      const size_t k = std::min(line.size() - 2, size_t(t * double(line.size() - 1)));
      const V3 along = (line[k + 1] - line[k]).normalized(), normal = lateral.cross(along).normalized();
      const double bank = pitch_of + scatter * grow.j() - 0.43 * p.droop * t;
      const double sweep = is_fern ? 0.18 + 0.59 * h : 0.26 + 0.89 * h * h;
      const V3 dir = (lateral * (side * std::cos(bank)) + normal * std::sin(bank) + along * sweep).normalized();
      const V3 across = (along + dir * -along.dot(dir)).normalized();
      const double envelope = std::pow(std::sin(PI * h), is_fern ? 0.75 : 0.62);
      const double length = p.height * 0.1 * p.leaf_size * (is_fern ? 0.48 + 4.68 * envelope : 0.62 + 2.47 * envelope) * (1 + grow.j() * 0.088);
      grow.leaves.blade(line.at(t), dir, across, length, origin, 0.81 + u * 0.33);
    }
  }
}

void growPalmFrond(Grower& grow, const Node& origin, double a, double u, double lateral_height) {
  const Recipe& p = grow.p;
  const double reach = p.height * p.spread * (1.04 - 0.49 * u) * (0.89 + 0.17 * grow.r());
  const V3 step = radial(a) * reach + up * (lateral_height * ((u - 0.54) * 0.44 + p.lift * 0.22 - p.droop * 0.16));
  const Limb rachis = grow.wood.limb(origin, step, p.radius * 0.24, 18, 7, 1, 0.18 + 0.18 * p.droop);
  const int pairs = int(rounded(p.density * (26 + 2 * p.forks)));
  for (int m = 0; m < pairs; m++)
    for (const int side : {-1, 1}) {
      const double t = 0.105 + 0.891 * (m + grow.leaves.random()) / pairs;
      const V3 dir = (radial(a + side * (1.22 - 0.88 * t)) + up * (0.26 - p.droop * (1.3 - t) + grow.j() * 0.17)).normalized();
      const double length = grow.leaves.scale * p.leaf_size * (0.98 + 2.8 * std::pow(std::sin(t * PI), 0.68)) * (1 + grow.j() * 0.16);
      grow.leaves.blade(rachis.at(t), dir, radial(a) + up * 0.16, length, origin, 0.78 + 0.35 * u);
    }
}

}  // namespace

void growFrond(Grower& grow, const Limb& trunk, const std::vector<Limb>& leaders, int i, double a, double u, double lateral_height) {
  const Limb& leader = leaders[size_t(i) % leaders.size()];
  if (grow.kind.traveller) growTravellerLeaf(grow, trunk, i, u);
  else if (grow.kind.fan_palm) growFan(grow, leaders, i, a, u);
  else if (grow.kind.wax_palm) growWaxFrond(grow, trunk, a, u);
  else if (grow.kind.feather) growFeather(grow, (grow.kind.feather->number("canes") ? leader : trunk).at(0.96 + 0.039 * u), a, u);
  else growPalmFrond(grow, leader.at(0.914 + 0.086 * u), a, u, lateral_height);
}

}  // namespace treegen
