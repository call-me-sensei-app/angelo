// Crowns with several leaders: eucalypts, figs, wattles and banksias. Ported from `scaffold` and `gumScaffold` in
// plants/australian-trees.js.
#include <algorithm>

#include "crowns.hpp"

namespace treegen {

Scaffold::Scaffold(Grower& grow, const Limb& trunk)
    : grow_(grow), form_(*grow.kind.leaders), random_(grow.p.seed + 31543), split_(std::min(0.85, grow.p.start / form_.height)) {
  if (form_.is_gum) growGum(trunk);
  else growWoodland(trunk);
}

void Scaffold::growGum(const Limb& trunk) {
  const Recipe& p = grow_.p;
  const double h = p.height, span = p.spread * h;
  phase_ = random_() * 2 * PI;
  gap_ = (0.17 + 0.17 * random_()) * 2 * PI;
  leaders_.push_back({trunk, phase_, 0, 0, form_.is_basal ? 0.36 : 0.9});
  const int count = std::min(form_.arms + int(3 * random_()) - 1, int(p.branches) - 1);
  for (int k = 0; k < count; k++) {
    const double rank = double(k) / count;
    const double angle = phase_ + gap_ / 2 + (2 * PI - gap_) * (k + 0.5 + 0.39 * r()) / count;
    const double t = form_.is_basal ? 0.012 + 0.042 * (k + 0.24 * (r() + 1)) / count
                                    : split_ + (1 - split_) * (0.56 * rank + 0.1 * (r() + 1) * (k ? 1 : 0.28));
    const Node base = trunk.at(t);
    const double strength = 0.59 + 0.57 * random_();
    V3 delta = radial(angle) * (span * form_.reach * strength * (1.21 - 0.31 * rank));
    const double target = form_.height - form_.drop * (1.18 - 0.58 * rank + 0.51 * r()) + 
                          (form_.is_basal ? 0.1 * strength - 0.38 * std::max(0.0, form_.reach * strength * (1.21 - 0.31 * rank) - 0.42) : 0);
    delta.y = std::max(h * 0.075, h * target - base.y);
    delta.x += p.lean * delta.y;
    const double radius = form_.is_basal ? 0.41 + 0.25 * strength : std::min(0.69 * strength, leaderRadius(form_, p.start, t) * 0.73);
    const double end_ratio = 0.073;
    const Limb path = grow_.wood.limb(base, delta, p.radius * radius, 18, 16, 1, -0.076 * form_.bend, end_ratio);
    leaders_.push_back({path, angle, radius, end_ratio, strength});
  }
  // A fork to the side takes over the crown, while the old leader thins out.
  if (!form_.is_basal && p.branches >= 4) {
    const double t = split_ + (1 - split_) * (0.44 + random_() * 0.24);
    const Node base = trunk.at(t);
    const double angle = phase_ + PI + r() * 0.82;
    V3 delta = radial(angle) * (span * (0.092 + 0.088 * random_()));
    delta.y = h * (0.85 + 0.05 * random_()) - base.y;
    delta.x += p.lean * delta.y;
    const double radius = std::min(0.47, leaderRadius(form_, p.start, t) * 0.73), end_ratio = 0.044;
    const Limb path = grow_.wood.limb(base, delta, p.radius * radius, 13, 16, 1, -0.096 * form_.bend, end_ratio);
    leaders_[0].weight = 0.5;
    leaders_.push_back({path, angle, radius, end_ratio, 0.9 + 0.66 * random_()});
  }
  // Strong leaders get more branches.
  counts_.assign(leaders_.size(), 0);
  for (int i = 0; i < int(p.branches); i++) {
    size_t slot = 0;
    for (size_t k = 1; k < leaders_.size(); k++)
      if ((counts_[k] + 0.52) / leaders_[k].weight < (counts_[slot] + 0.52) / leaders_[slot].weight) slot = k;
    slots_.push_back({int(slot), counts_[slot]++});
  }
}

void Scaffold::growWoodland(const Limb& trunk) {
  const Recipe& p = grow_.p;
  const double h = p.height, span = p.spread * h;
  phase_ = grow_.r() * PI;
  leaders_.push_back({trunk, phase_, 0.39});
  const int count = std::min(form_.arms, int(p.branches) - 1);
  for (int k = 0; k < count; k++) {
    // The unions are at different heights, and the gaps between the leaders uneven. The lowest are the longest.
    const double rank = double(k) / count;
    const double angle = phase_ + k * 2 * PI / count + grow_.r() * (0.22 + 0.24 * p.irregularity);
    const Node base = trunk.at(form_.is_basal ? 0.012 + 0.041 * rank : split_ + (1 - split_) * rank * 0.64);
    V3 delta = radial(angle) * (span * form_.reach * (1.09 - 0.29 * rank + grow_.r() * 0.19));
    const double top = form_.height - form_.drop * (1.14 - 0.87 * rank + 0.38 * grow_.r());
    delta.y = std::max(0.052 * h, h * top - base.y);
    delta.x += p.lean * delta.y;
    const double radius = form_.is_basal ? 0.67 + 0.14 * grow_.r() : 0.58 - 0.29 * rank + 0.053 * grow_.r();
    const Limb path = grow_.wood.limb(base, delta, p.radius * radius, 18, 16, 1, (form_.is_basal ? -0.118 : -0.056) * form_.bend, 0.095);
    leaders_.push_back({path, angle, radius * 0.55});
  }
}

Scaffold::Fork Scaffold::branch(int i, double azimuth) {
  const Recipe& p = grow_.p;
  const double h = p.height, span = p.spread * h;
  if (form_.is_gum) {
    const auto [slot, order] = slots_[size_t(i)];
    const Leader& leader = leaders_[size_t(slot)];
    // The highest branch goes on where its leader tapers out, so that no leader sticks out above its own leaves.
    const bool is_last = order == counts_[size_t(slot)] - 1;
    const double u = is_last ? 0.97 : (order + 0.5 + 0.26 * r()) / (counts_[size_t(slot)] - 0.3);
    const double start = slot ? (form_.is_full ? 0.24 : 0.32) : split_ + 0.22 * (1 - split_);
    const double t = start + (1 - start) * u;
    const Node base = leader.path.at(t);
    const double sign = (order + slot) % 2 ? 1 : -1;
    const double heading = leader.angle + sign * (is_last ? 0.3 : 0.86 + 0.51 * (1 - u)) + r() * 0.42 * sign;
    const double direction = slot ? std::max(phase_ + gap_ * 0.28, std::min(phase_ + 2 * PI - gap_ * 0.28, heading)) : heading;
    const double reach = span * (slot ? 0.43 : 0.29) * (is_last ? 0.58 : 1) * (1.11 - 0.44 * u + 0.25 * r()) * (0.72 + 0.28 * leader.weight);
    const double edge = std::min(1.0, std::hypot(base.x - p.lean * base.y, base.z) / span);
    // How high it may go depends on where it ends, so that none leaves the dome.
    const double x = base.x - p.lean * base.y + 0.9 * reach * std::cos(direction), z = base.z + 0.9 * reach * std::sin(direction);
    const double end = std::min(1.0, std::hypot(x, z) / span);
    const double available = std::max(h * 0.026, h * (0.95 - 0.36 * std::pow(end, 1.5)) - base.y);
    const double rise = std::min(available, reach * (0.36 + 0.68 * p.lift + 0.33 * r()));
    const double parent = slot ? gumRadius(leader.radius, t, 1, p.tip_radius, leader.end_ratio) : leaderRadius(form_, p.start, t);
    return {base, direction, reach, rise, edge, parent * (0.38 + 0.1 * leader.weight) / 1.28, true, is_last};
  }
  const int n = int(leaders_.size()), slot = i % n, order = i / n;
  const Leader& leader = leaders_[size_t(slot)];
  const int count = int(std::ceil((p.branches - slot) / n));
  const double u = (order + 0.53 + 0.18 * grow_.r()) / count;
  const double start = slot ? (form_.is_full ? 0.22 : 0.38) : split_ + 0.34 * (1 - split_);
  const double t = order == count - 1 ? 0.987 : start + (1 - start) * u;
  const Node base = leader.path.at(t);
  const double sign = (order + slot) % 2 ? 1 : -1;
  const double direction = slot ? leader.angle + sign * (1.42 - u + 0.42 * grow_.r()) : azimuth;
  const double reach = span * (slot ? 0.46 : 0.36) * (1.25 - 0.45 * u + grow_.r() * (0.16 + 0.21 * p.irregularity));
  // The highest sprays stay near the middle. A long low branch may turn up again, but not all to one height.
  const double x = base.x - p.lean * base.y + 0.77 * reach * std::cos(direction), z = base.z + 0.77 * reach * std::sin(direction);
  const double edge = std::min(1.0, std::hypot(x, z) / span);
  const double fall = form_.is_full ? 0.45 : form_.is_basal ? 0.32 : 0.29;
  const double top = 0.93 - (1 - p.start) * (fall * edge * edge + 0.215 * (1 - u)) + grow_.r() * (form_.is_full ? 0.068 : 0.108);
  const double rise = (h * top - base.y) * (0.46 + 0.84 * p.lift) * (slot ? 0.66 + 0.27 * u : 1);
  return {base, direction, reach, rise, edge, leader.radius * (1.26 - 0.74 * t), false, false};
}

}  // namespace treegen
