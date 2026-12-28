// Where the flowers of a tree stand, if they have a design of their own: whole heads as cards, on streams of their own,
// so that more or fewer of them move neither a leaf nor a branch. Ported from `inflorescences` and `openShoots` in
// grow.js.
#include <algorithm>
#include <map>
#include <numeric>

#include "flower_heads.hpp"
#include "foliage.hpp"

namespace treegen {

Flowering::Flowering(const Row& design, const Recipe& p)
    : design(design), outer(design.number("outer")), light(design.number("light", 1)), random(p.seed + 7717) {
  const FlowerHead head(design, p);
  half_width = head.halfWidth();
  // Settings count as shares of what is usual for the species.
  const bool has_own = design.has("own.length");
  rate = has_own ? p.organ_density / design.number("own.0") : 1;
  size = design.number("size") * (has_own ? p.organ_size / design.number("own.1") : 1);
}

void Foliage::heads(const Limb& line, double count, double from, double to, const V3& cluster,
                    const std::function<double(double)>& radius) {
  if (!flowering_ || !p_.density) return;
  if (flowering_->outer && !radius) flowering_->waiting.push_back({line, count, from, to, cluster});
  else placeHeads(line, count, from, to, cluster, radius);
}

void Foliage::placeHeads(const Limb& line, double count, double from, double to, const V3& cluster,
                         const std::function<double(double)>& radius) {
  Flowering& flowering = *flowering_;
  Random& rand = flowering.random;
  const std::string_view pose = flowering.design.text("pose");
  const int heads = int(std::floor(count * (flowering.rate * std::min(1.4, p_.density)) + rand()));
  for (int i = 0; i < heads; i++) {
    const double t = std::min(1.0, from + (to - from) * (1 - (i + 0.7 * rand()) / heads));
    V3 start = line.at(t);
    const double a = rand() * 2 * PI;
    const V3 around = radial(a);
    if (radius) start += around * radius(t);
    V3 outward{start.x - cluster.x, 0, start.z - cluster.z};
    outward = (outward.lengthSq() < 1e-8 ? around : outward).normalized();
    V3 dir;
    if (pose == "sun") {
      // Faces the open sky from the outside of the crown.
      const V3& top = trunk->points.back();
      dir = V3{start.x - top.x * 0.6, 0, start.z - top.z * 0.6}.normalized() + up * 0.75 + around * 0.4;
    } else if (pose == "up") {
      dir = up + around * 0.26 + outward * 0.12;
    } else if (pose == "down") {
      dir = -up + around * 0.3;
    } else if (pose == "plumb") {
      dir = -up + around * 0.05;
    } else if (pose == "hang") {
      dir = around * 0.75 + outward * 0.4 + up * -0.75;
    } else if (pose == "droop") {
      dir = around * 0.8 + outward * 0.35 + up * (-0.35 + 0.5 * rand());
    } else {
      dir = radius ? around + up * 0.1 : outward * 0.62 + around * 0.62 + up * 0.62;
    }
    dir = dir.normalized();
    V3 side = radial(a + PI / 2);
    side = (side + dir * -side.dot(dir)).normalized();
    const double size = scale * p_.leaf_size * flowering.size * (0.86 + 0.28 * rand());
    // A model takes the place of each card if the leaves are models too. Otherwise two cross.
    if (is_detailed_) {
      blade(start, dir, side, size, cluster, 1.5 * flowering.light, flowering.half_width, true, 0);
      continue;
    }
    for (int k = 0; k < 2; k++)
      blade(start, dir, k ? side.turned(dir, PI / 2) : side, size, cluster, 1.5, flowering.half_width, true, k);
  }
}

// Some trees flower at the surface of their crown, and not on the sprouts of the bole. That takes to know all shoots.
void Foliage::openShoots() {
  if (!flowering_ || flowering_->waiting.empty()) return;
  const std::vector<Flowering::Shoot> shoots = std::move(flowering_->waiting);
  const double h = p_.height, crest = flowering_->design.number("crest");
  std::vector<V3> middles;
  std::vector<double> heights;
  for (const auto& shoot : shoots) {
    middles.push_back(shoot.line[shoot.line.size() / 2]);
    heights.push_back(middles.back().y);
  }
  const auto bin = [&](const V3& at) {
    return 12 * int(std::floor(10 * at.y / h)) + int(std::floor((std::atan2(at.z, at.x) / PI + 1) * 5.99));
  };
  std::map<int, double> widest;
  for (const V3& at : middles) {
    double& reach = widest[bin(at)];
    reach = std::max(reach, std::hypot(at.x, at.z));
  }
  const double stem = std::max(p_.radius * (h / 10) * 1.6, 0.095 * h);
  // The few lowest shoots hang in front of the bole and stay leafy.
  std::ranges::sort(heights);
  const double low = heights[size_t(double(shoots.size()) * 0.03)];
  std::vector<double> shares;
  for (const V3& at : middles) {
    const V3 axis = trunk->at(at.y / h);
    const bool is_low = at.y < low || (at.y < (p_.start + 0.18) * h && std::hypot(at.x - axis.x, at.z - axis.z) < stem);
    const double reach = std::hypot(at.x, at.z) / std::max(0.01, widest[bin(at)]);
    shares.push_back(is_low ? 0 : 1 - flowering_->outer * (1 - square(std::max(reach, (at.y / h - 0.6) * 2.5))));
  }
  if (crest) {
    // The flowers gather in the sun on top of each dome of the crown.
    const auto cell = [&](const V3& at) { return int(400 * rounded(at.x / (0.05 * h)) + rounded(at.z / (0.05 * h))); };
    std::map<int, double> roof;
    for (const V3& at : middles) {
      double& top = roof[cell(at)];
      top = std::max(top, at.y);
    }
    for (size_t i = 0; i < shares.size(); i++) {
      const V3& at = middles[i];
      shares[i] *= std::max(0.0, 1 - (roof[cell(at)] - at.y) / (crest * h)) * clamp((at.y / h - p_.start) * 3, 0.1, 1);
    }
  }
  const double mean = std::accumulate(shares.begin(), shares.end(), 0.0) / double(shares.size());
  for (size_t i = 0; i < shoots.size(); i++) {
    const auto& [line, count, from, to, cluster] = shoots[i];
    if (shares[i] > 0) placeHeads(line, count * (shares[i] / mean), from, to, cluster, {});
  }
}

}  // namespace treegen
