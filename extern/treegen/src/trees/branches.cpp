#include "branches.hpp"

#include <algorithm>

#include "../plants/surfaces.hpp"

namespace treegen {

std::vector<Storey> branchStoreys(const Recipe& p) {
  // From a stream of its own, so that a missing branch does not turn its neighbours.
  Random random(p.seed + 2639);
  std::vector<Storey> storeys;
  while (double(storeys.size()) < p.branches) {
    const double start = double(storeys.size());
    const int count = int(std::min(p.branches - start, 4 + std::floor(3 * random())));
    const double phase = 2 * PI * random();
    for (int i = 0; i < count; i++) {
      const double f = (i + 0.5) / count;
      // Climbs to the far side each time, or the branches would wind up a narrow crown like a staircase.
      storeys.push_back({(start + count * (0.38 + 0.19 * f + 0.09 * random())) / p.branches,
                         phase + (i % 2 * ((count + 1) / 2) + i / 2) * 2 * PI / count});
    }
  }
  return storeys;
}

int Branches::shootsPerFork(const Kind& k) { return k.giant || k.dawn ? 6 : k.spruce || k.larch ? 4 : k.willow ? 5 : k.oak ? 9 : 6; }

// --- Outline ------------------------------------------------------------------

CrownShell::CrownShell(const Recipe& p, const Limb& trunk, bool is_flat)
    : axis_(trunk[size_t(rounded(double(trunk.size() - 1) * 0.7))]), top_(p.height * 0.965), wide_(p.height * p.spread), is_flat_(is_flat) {
  const double foot = p.height * p.start;
  middle_ = foot + (top_ - foot) * (is_flat ? 0.68 : 0.4);
  depth_ = 1.5 * (middle_ - foot);
}

V3 CrownShell::limb(double a, double u, double jitter) const {
  jitter = clamp(jitter, 0.84, 1.08);
  if (is_flat_) return V3{axis_.x, top_ * (0.85 + 0.1 * u), axis_.z} + radial(a) * (wide_ * 0.86 * jitter * std::pow(1 - u, 0.6));
  const double s = std::min(0.97, 1.4 * u - 0.42);
  // The lowest branch stands alone and must not be the longest. The highest ones close the crown over the middle.
  const double peak = std::max(0.0, (u - 0.75) / 0.25);
  const double k = 0.77 * jitter * (1 - 0.24 * std::pow(1 - u, 7)) * (1 - peak) + 0.9 * peak;
  return V3{axis_.x, middle_ + s * k * (s > 0 ? top_ - middle_ : depth_), axis_.z} +
         radial(a) * (wide_ * std::sqrt(1 - s * s) * k * (1 - 0.55 * peak));
}

V3 CrownShell::trim(const V3& point, double limit) const {
  const V3 centre{axis_.x, middle_, axis_.z}, d = point - centre;
  const double far = std::hypot(d.x / wide_, d.z / wide_, d.y / (d.y > 0 ? top_ - middle_ : depth_));
  return far > limit ? centre + d * (limit / far) : point;
}

Branches::Branches(Grower& grow, const Limb& trunk, const std::vector<Limb>& leaders, const std::vector<double>& stem_angles,
                   const HeightResponse& response, double lateral_height)
    : grow_(grow),
      p_(grow.p),
      kind_(grow.kind),
      trunk_(trunk),
      leaders_(leaders),
      stem_angles_(stem_angles),
      response_(response),
      lateral_height_(lateral_height),
      fruit_rate_(p_.species == "Annona crassiflora"    ? 0.09
                  : p_.species == "Sweet Cherry Tree" ? 0.3
                  : p_.shape == "citrus"              ? 0.26
                                                      : 0.19),
      dome_(kind_.palm || kind_.bush || kind_.swept || kind_.coast ? 0
            : kind_.ghaf                                           ? 0.85
            : kind_.sea_grape                                      ? 0.5
            : kind_.crown                                          ? crownDome(*kind_.crown, p_)
                                                                   : 0),
      crown_top_(trunk.points.back().y),
      is_spired_((grow.leaves.has_native_boughs || (kind_.crown && kind_.crown->is_pointed)) && !kind_.bush && !kind_.domed &&
                 p_.habit != "pollarded"),
      has_bole_(kind_.crown && !kind_.crown->bole.empty()),
      is_native_(grow.leaves.has_native_boughs),
      is_detailed_(isTreeMesh(p_)),
      is_cherry_(p_.species == "Black Cherry"),
      is_sassafras_(p_.species == "Sassafras"),
      is_norway_(p_.species == "Norway Spruce"),
      is_trumpet_(p_.species == "Trumpet Tree" && p_.shape == "maple" && p_.organ == "native"),
      is_cannonball_(p_.species == "Cannonball Tree"),
      is_andean_oak_(p_.species == "Andean Oak"),
      is_tawa_(p_.species == "Tawa"),
      is_mango_(p_.species == "Mango"),
      is_tupelo_(p_.species == "Black Tupelo"),
      is_sweetgum_(p_.species == "Sweetgum"),
      is_southern_magnolia_(p_.species == "Southern Magnolia"),
      is_tamarack_(p_.species == "Tamarack") {
  const bool has_storeys = grow.leaves.profile.spruce || kind_.spruce || kind_.larch || kind_.redwood || kind_.bald;
  if (is_native_ && has_storeys && !(kind_.crown && kind_.crown->tiers)) storeys_ = branchStoreys(p_);
  if (dome_) shell_.emplace(p_, trunk, kind_.crown && kind_.crown->flat);
}

// Hemlocks, deodars and redcedars let their leader nod.
void Branches::growTip() {
  if (!is_spired_) return;
  const Recipe& p = p_;
  const std::string_view name = p.species;
  Wood& wood = grow_.wood;
  Foliage& leaves = grow_.leaves;
  // On streams of its own, which leaves the branches as they were.
  wood.random = Random(p.seed + 60493);
  leaves.random = Random(p.seed + 61381);
  const bool is_alaskan = name.find("Alaska Yellow") != name.npos;
  const bool is_lax = kind_.deodar || is_alaskan || name.find("Hemlock") != name.npos || name.find("Western Redcedar") != name.npos;
  const double nod = name == "Alaska Yellow Cedar" ? 0.95 : is_lax ? 0.42 : 0.06;
  // Leaves like scales lie close to the shoot, so a thin leader would look like a bare spike. It gets full sprays and
  // stays short.
  constexpr std::string_view clasping[] = {"fan", "cypress", "trimerous", "awl", "sequoia", "lance"};
  const auto& cords = leaves.profile.branchlet;
  const bool is_scaly = cords && !leaves.profile.spruce && !leaves.profile.pine && std::ranges::find(clasping, cords->layout) != std::end(clasping);
  const double size = p.height * (0.056 + 0.01 * wood.random()) * (is_scaly ? 0.7 : 1);
  V3 step = radial(wood.random() * 2 * PI) * (size * nod);
  step.y = size;
  const V3 top = trunk_.points.back();
  const Limb line = wood.limb(trunk_.at(0.97), step, std::max(p.radius * 0.025, 0.004), is_lax ? 7 : 4, 4, 3, nod * 0.4, 0.3);
  leaves.spray(line, top, is_scaly ? 0.92 : 1.05, is_scaly ? 1.3 : 1.1, 0, is_scaly ? 0.72 : 0.36);
  // Short shoots join it to the branches below.
  const double turn = wood.random() * 2 * PI;
  for (int i = 0; i < 9; i++) {
    const double t = i / 9.0;
    V3 twig = radial(turn + i * 2.39996) * (size * (0.46 - 0.36 * t) * (0.9 + 0.2 * wood.random()));
    twig.y = size * (is_lax ? -0.08 : 0.12);
    const Node origin = i < 3 ? trunk_.at(0.955 + 0.014 * i) : line.at(t - 0.3);
    const Limb side = wood.limb(origin, twig, std::max(p.radius * 0.012, 0.002), 3, 3, 3, is_lax ? 0.12 : 0, 0.3);
    leaves.spray(side, top, is_scaly ? 0.9 : 1.02, 0.55, 0, is_scaly ? 0.85 - 0.3 * t : 0.42 - 0.18 * t);
  }
}

// --- Shape of the crown -------------------------------------------------------

// How far a branch reaches at a height, as a share of the widest part of the crown.
double Branches::reachShare(double u, double a, double tier) const {
  const Kind& k = kind_;
  const auto pw = [](double x, double n) { return std::pow(x, n); };
  const double s = std::sin(PI * u), left = 1 - u;
  double share = k.spruce ? pw(left, 0.82) : pw(left, k.oak ? 0.3 : 0.47) * (0.84 + 0.27 * std::sin(u * PI));
  if (k.grandidier) share = 1 - 0.57 * u;
  if (k.pohutukawa || k.palo || k.silk || k.fever) share = 1.06 - 0.74 * u;
  if (k.brazil || k.tualang) share = 1.07 - 0.76 * u;
  if (k.guanacaste) share = 1.18 - 0.77 * u;
  if (k.bristle) share = (0.69 + 0.33 * s) * (1 - 0.4 * u);
  if (k.swiss) share = (0.87 + 0.26 * s) * pw(left, 0.52);
  if (k.patula) share = (0.88 + 0.22 * s) * pw(left, 0.64) * (0.88 + 0.17 * std::sin(37 * u));
  if (k.mountain_birch || k.andean || k.argan) share = 1.1 - 0.71 * u;
  if (k.apple || k.rhodo) share = (0.76 + 0.47 * s) * (1 - 0.44 * u);
  if (k.orange) share = 0.43 + 0.69 * pw(std::sin(PI * (0.062 + 0.934 * u)), 0.73);
  if (k.sea_grape || k.ghaf) share = 1.16 - 0.76 * u;
  if (k.alder) share = 0.68 * pw(left, 0.48);
  if (k.jack) share = pw(left, 0.42);
  if (k.birch) share = pw(left, 0.52) * (0.57 + 0.28 * s);
  if (k.silver_birch) share = pw(left, 0.47) * (0.68 + 0.45 * s);
  if (k.tulip) share = pw(left, 0.43) * (0.64 + 0.43 * s);
  if (k.oak) share = pw(left, 0.43) * (0.99 + 0.195 * s);
  if (k.cypress) share = (0.966 + 0.079 * s) * pw(left, 0.31);
  if (k.yew) share = (1.039 + 0.29 * s) * pw(1 - u * u, 0.39);
  if (k.yellowwood) share = 0.85 + 0.28 * s - 0.43 * u;
  if (k.kauri) share = 0.91 + 0.23 * s - 0.56 * u;
  if (k.umbrella) share = 1 - 0.47 * u;
  if (k.willow && !k.ghaf) share = 1 - 0.58 * u;
  if (k.cedar) share = pw(left, 0.65);
  if (k.gum) share = pw(left, 0.31);
  if (k.baobab) share = 0.86 - 0.54 * u;
  if (k.olive) share = 0.9 - 0.55 * u;
  if (k.poinciana || k.banyan) share = 1 - 0.74 * u;
  if (k.redwood) share = pw(left, 0.59) * (0.81 + 0.29 * s);
  if (k.ginkgo) share = (0.65 + 0.41 * s) * pw(left, 0.52);
  if (k.bald) share = pw(left, 0.7);
  if (is_sweetgum_) share = pw(left, 0.75);
  if (is_southern_magnolia_) share = pw(left, 0.5) * (0.99 + 0.15 * s);
  if (k.fig || k.cork || k.marula || k.floss) share = 1.06 - 0.68 * u;
  if (k.black_pine) share = pw(left, 0.29);
  if (k.white_pine) share = pw(left, 0.52);
  if (k.deodar) share = pw(left, 0.74);
  if (k.stone) share = 1.04 - 0.71 * u;
  if (k.rainbow) share = pw(left, 0.39) * (0.89 + 0.28 * s);
  if (k.aspen) share = (0.88 + 0.55 * s) * pw(left, 0.43);
  if (k.kapok) share = 1.17 - 0.91 * tier;
  if (k.mangrove || k.redbud || k.chain) share = 0.98 - 0.64 * u;
  if (k.larch) share = pw(left, is_tamarack_ ? 0.79 : 0.67);
  if (k.beech) share = 0.58 + 0.49 * std::sin(PI * (u + 0.05)) - 0.39 * u;
  if (is_mango_) share = (0.98 + 0.22 * s) * (1 - 0.57 * u);
  if (is_tupelo_) share = pw(left, 0.61) * (0.79 + 0.41 * s);
  if (is_tawa_) share = 0.37 + 0.67 * pw(std::sin(PI * (0.1 + 0.89 * u)), 0.68);
  if (k.crown) share = branchReach(k.crown->widths, u);
  // Uneven branches leave windows between the sprays.
  if (is_cherry_) share *= 0.94 + 0.32 * std::sin(3 * a + 7 * u);
  if (k.river_birch) share *= 0.76;
  if (k.broadleaf) share *= k.broadleaf->lower + (k.broadleaf->upper - k.broadleaf->lower) * u;
  return share;
}

// How much higher a branch ends than it starts. Draws random numbers only for the kinds that apply.
double Branches::rise(double u, double a, double base, double reach, double tier) {
  const Kind& k = kind_;
  const double h = p_.height, lift = p_.lift, above = h - base;
  double y;
  if (k.spruce || k.cedar) y = h * (0.025 + (lift - 0.14) * 0.16 + 0.022 * r());
  else y = above * (lift * (0.71 + 0.27 * u) + 0.15 * u + 0.115 * r());
  if (k.grandidier) y = (h * (0.88 + 0.053 * u) - base) * (0.7 + lift + 0.21 * r());
  if (k.pohutukawa || k.palo || k.fever) y = above * (lift * (0.52 + 0.76 * u) + 0.15 * r());
  if (k.silk) y = (h * (0.63 + u * 0.19) - base) * (0.51 + lift + 0.12 * r());
  if (k.kauri || k.brazil || k.tualang) y = (h * (0.73 + 0.14 * u) - base) * (0.47 + lift) + h * r() * 0.05;
  if (k.guanacaste) y = (h * (0.58 + 0.21 * u) - base) * (0.46 + lift + 0.1 * r());
  if (k.swiss || k.patula) y = h * (0.042 + lift * 0.22 + 0.02 * r());
  if (k.bristle) y *= 0.67 + 0.52 * r();
  if (k.orange || k.apple || k.argan || k.rhodo || k.sea_grape) y = (h * (0.73 + 0.26 * u) - base) * (0.26 + 0.5 * lift + 0.095 * r());
  if (k.orange) y = h * (0.04 + 0.12 * u + 0.04 * r());
  if (k.ghaf) y = (h * 0.9 - base) * (0.63 + lift * 0.53 + 0.09 * r());
  if (k.jack) y *= 0.74 + 0.42 * r();
  if (k.oak) y = above * (lift * (0.26 + 0.92 * u) + 0.1 * r());
  if (k.cypress) y = h * (1 - u) * lift * 0.119;
  if (k.yew) y = h * (0.19 + lift * 0.29 + 0.39 * u) * (1 - 0.92 * u);
  if (k.yellowwood) y = (h * (0.671 + 0.26 * u) - base) * (lift + 0.31) + 0.037 * h * r();
  if (k.umbrella) y = (h * 0.886 - base) * (0.96 + 0.1 * r()) * lift * 1.85;
  if (k.baobab || k.olive) y = above * (lift * (0.51 + u * 0.78) + 0.2 * r());
  if (k.poinciana || k.banyan) y = (h * ((k.banyan ? 0.44 : 0.62) + u * 0.29) - base) * (0.47 + lift + 0.09 * r());
  if (k.redwood || k.bald) y = h * (0.021 + (lift - 0.23) * 0.19 + 0.02 * r() + 0.038 * std::pow(u, 18));
  if (k.fig || k.marula || k.cork || k.floss) y = above * (lift * (0.52 + 0.72 * u) + 0.17 * r());
  // Smaller trees fill the space above their first low fork unevenly.
  if (k.cork || k.olive || k.palo || k.argan) y += above * (0.125 * (1 - u) + 0.068 * std::sin(a * 3.0));
  if (k.white_pine || k.black_pine || k.deodar) y = h * (0.026 + 0.18 * (lift - 0.31) + 0.043 * r());
  if (k.stone) y = (h * (0.77 + u * 0.15) - base) * (lift + 0.46);
  if (k.kapok) y = h * (0.05 + 0.08 * tier + 0.21 * (lift - 0.53) + 0.04 * r());
  if (k.larch) y = h * (0.021 + 0.17 * (lift - 0.25) + 0.024 * r() + 0.026 * u);
  if (k.dawn) y = h * (0.034 + 0.16 * (lift - 0.4) + 0.041 * u + 0.012 * r());
  if (k.giant) y = h * (0.007 + 0.17 * (lift - 0.34) + 0.097 * u + 0.014 * r());
  if (k.mangrove || k.redbud || k.chain) y = above * (lift * (0.66 + 0.51 * u) + 0.13 * r());
  // A dome: the outermost branches end below the leader in the middle.
  if (k.babul) y = (h * (0.405 + 0.56 * u + r() * 0.043) - base) * (0.68 + lift);
  if (k.jujube || k.hingot) y = (h * (0.34 + 0.6 * u + r() * 0.087) - base) * (0.57 + lift);
  if (is_andean_oak_) y = (h * (0.186 + 0.72 * u + 0.058 * r()) - base) * (0.43 + lift);
  if (k.silver_birch) y = above * (lift * (0.54 + 0.36 * u) + 0.145 * r());
  if (k.birch) y = above * (lift * (0.39 + 0.35 * u) + 0.077 * r());
  if (k.aspen) y = above * (0.38 * lift + 0.22 * u + 0.086 * r());
  if (k.ginkgo) y = above * (0.41 * lift + 0.047 * r() + 0.29 * u);
  if (k.quadrijuga) y = (h * (0.64 + 0.29 * u + 0.105 * r()) - base) * (0.47 + lift);
  // Old low branches can hang, while the upper ones still reach for the light.
  if (k.crown) y -= reach * k.crown->lower_drop * square(1 - u);
  if (dome_) y *= 1 - 0.52 * dome_ * std::pow(1 - u, 1.4);
  return y;
}

double Branches::arch(double u, const std::optional<Scaffold::Fork>& fork) {
  const Kind& k = kind_;
  if (fork && fork->is_gum) return 0.062 + 0.027 * r() - 0.021 * k.leaders->bend;
  if (fork) return k.leaders->bend * (0.112 * r() + (k.leaders->is_full ? 0.073 : -0.026));
  if (k.silver_birch) return 0.13 + 0.16 * (1 - u) * p_.droop;
  if (k.ginkgo) return -0.093 * (1 - u);
  if (k.crown) return k.crown->arch * (1 - 0.55 * u) + 0.027 * r();
  if (k.stone || k.kapok || k.larch || k.patula) return -0.12;
  if (k.chain) return 0.18;
  if (k.spruce || k.redwood) return -0.09;
  if (k.willow) return k.ghaf ? 0.145 : 0.24;
  if (k.umbrella) return 0.11;
  return (k.oak ? 0.094 - 0.123 * u : 0) - 0.012 + 0.087 * r();
}

Branches::Place Branches::placeOf(int i) const {
  const int stems = int(leaders_.size());
  Place place{.order = i / stems, .is_highest = i + stems >= int(p_.branches)};
  if (stem_angles_.empty()) return place;
  place.stem = i % stems;
  place.is_last = place.is_highest;
  place.spread = std::fmod(place.stem * 0.618034 + place.order * 0.38, 1);
  place.rung = (place.order + place.spread) / std::max(1.0, std::floor((p_.branches - 1) / stems));
  return place;
}

// Conifers with one straight trunk narrow to its tip. The last branches, their shoots and their needles all get smaller,
// so that the crown closes in a point.
double Branches::tipScale(double y) const {
  if (!is_spired_) return 1;
  const double share = kind_.crown && kind_.crown->is_pointed ? 0.5 : grow_.leaves.profile.pine || kind_.narrow || kind_.deodar ? 0.27 : 0.2;
  return std::min(1.0, 0.16 + (crown_top_ - y) / (share * p_.height));
}

// Leafy twigs for the tip of a stem, which would end bare otherwise.
void Branches::clotheTip(const Limb& leader, double radius, const V3& base) {
  Wood& wood = grow_.wood;
  const double h = p_.height;
  for (int k = kind_.andean ? 0 : 4; k < 9; k++) {
    V3 step = radial(k * 2.4 + 0.5 * r());
    step *= h * (0.045 + 0.02 * wood.random());
    step.y = h * (0.02 + 0.022 * wood.random());
    grow_.leaves.spray(wood.limb(leader.at(0.8 + 0.022 * k), step, radius * 0.11, 3, 4, 3), base, 1, 1.3);
  }
}

void Branches::grow(int i, double u, double a, const std::optional<Scaffold::Fork>& fork) {
  const Recipe& p = p_;
  const Kind& k = kind_;
  Wood& wood = grow_.wood;
  const double h = p.height;
  const auto tiered = [&](int tiers, double low, double spread) { return (std::floor(u * tiers) + low + spread * r()) / tiers; };
  const double tier = !storeys_.empty()             ? storeys_[size_t(i)].t
                      : k.crown && k.crown->tiers   ? tiered(k.crown->tiers, 0.45, 0.17)
                      : k.kapok                     ? tiered(4, 0.4, 0.15)
                      : k.layered                   ? tiered(6, 0.46, 0.14)
                                                    : u;
  const Place place = placeOf(i);
  const auto [stem, order, is_highest, is_last, spread, rung] = place;
  // Some branches stand between the storeys, so that no bare rings of trunk are left.
  const double level = is_native_ ? u + (tier - u) * (storeys_.empty() ? 0.26 : 0.2) : tier;
  if (stem > 0) a = stem_angles_[size_t(stem)] + (order % 2 ? -1 : 1) * (is_last ? 0.25 : 0.7) + 0.35 * r();
  const double low = std::max(p.start, 0.1);
  const double t = is_last || (is_highest && k.andean) ? 0.985
                   : stem >= 0   ? low + (0.88 - low) * rung
                   : k.grandidier ? 0.74 + 0.21 * p.start + u * (0.25 - 0.21 * p.start)
                   : has_bole_  ? p.start + (0.986 - p.start) * (0.33 + 0.67 * level)
                                : p.start + (0.986 - p.start) * level;
  const Limb& leader = leaders_[size_t(i) % leaders_.size()];
  const Node base = fork ? fork->base : leader.at(t);
  const double share = reachShare(u, a, tier);
  const double tip_scale = tipScale(base.y), room = crown_top_ - base.y;
  double reach = fork ? fork->reach : h * p.spread * share * (0.87 + (0.11 + 0.28 * p.irregularity) * r());
  if (is_spired_) reach = std::min(reach, 0.006 * h + 0.5 * room);
  double y = rise(u, a, base.y, reach, tier);
  if (fork) y = fork->rise;
  // The youngest branches still point up, but stay below the top together with their twigs.
  if (is_spired_)
    y = std::min(std::min(y, 1.3 * room) + (1 - tip_scale) * reach * (k.deodar ? 0.2 : 0.7), std::max(y * tip_scale, 0.8 * room));

  V3 d = radial(a) * (reach * (k.umbrella ? 0.96 : 0.77)) + up * (y * (k.umbrella ? 0.97 : 0.83));
  if (k.mountain_birch || (k.andean && !k.quadrijuga) || k.bristle || k.sea_grape) d.x += reach * (k.mountain_birch ? 0.48 : 0.3);
  if (k.snow || k.lenga) d.x += reach * (k.snow ? 0.43 : 0.58);
  if (k.swept || k.black_pine) d.x += reach * (k.black_pine ? 0.36 : 0.56);
  if (shell_ && !fork) {
    const double high = is_last ? (stem ? 0.5 + 0.34 * spread : 0.9) : stem > 0 ? 0.1 + 0.62 * rung : stem ? u : 0.5 + 0.38 * rung;
    d = d.lerp(shell_->limb(a, high, reach / (h * p.spread * share)) - base, dome_);
  }
  if (k.quadrijuga && is_highest) {
    // Carries its stem on, so it must not turn back over the crown.
    const V3 heading = (leader.points.back() - leader[leader.size() - 4]).normalized();
    d += heading * std::max(0.0, 0.75 * d.length() - d.dot(heading));
  }
  if (shell_ && !fork) d = shell_->trim(d + base) - base;
  const double radius = fork ? p.radius * fork->radius
                             : p.radius * (k.grandidier || has_bole_ ? 0.46 - 0.2 * u : 0.48 - 0.405 * u) *
                                   (k.spruce || k.redwood ? 0.44 : k.gum || k.oak ? 1.04 : 1);
  const double bend = arch(u, fork);
  const Limb main = wood.limb(base, d, radius, 12, p.isCloseup() ? 24 : 16, 1, bend);
  if (k.bristle && (i % 4 == 0 || (i % 3 == 0 && u > 0.64))) {
    // The oldest branches toward the wind are bare.
    V3 prong = radial(a - 0.6) * (h * 0.089);
    prong.y = h * (0.12 + 0.08 * r());
    wood.limb(main.at(0.68), prong, std::min(radius * 0.38, childCap(taperRadius(radius, 0.68, 1, p.tip_radius))), 7, 6, 2, -0.07);
    return;
  }
  if (is_highest && (k.andean || stem == 0)) clotheTip(leader, radius, base);
  if (grow_.leaves.organ == "redbud") grow_.leaves.flowers(main, base, 1.19);
  if (const double count = grow_.leaves.blossoms ? grow_.leaves.blossoms->number("wood") : 0)
    grow_.leaves.heads(main, count, 0.16, 0.9, base, [&](double t) { return 0.9 * taperRadius(radius, t, 1, 0.027); });
  hangRoots(main, u);
  const int forks = fork && fork->is_gum ? std::max(1, int(rounded(p.forks * (0.69 + 0.12 * r())))) : int(p.forks);
  const Branch branch{i, u, a, fork, std::hypot(reach, y * response_.lateral), radius, tip_scale, stem, is_highest, is_last};
  for (int f = 0; f < forks; f++) growFork(branch, main, f, forks);
}

// Old roots have fused in clusters, with smaller ones around them.
void growPillar(Grower& grow, const Node& top, const V3& foot, double girth) {
  Wood& wood = grow.wood;
  std::swap(wood.random, grow.props);
  Random& draw = wood.random;
  wood.limb(foot, top - foot, girth, 14, 10, 1, 0, 0.5, false, Landing::base);
  for (int q = int(3 * draw()); q > 0; q--) {
    const V3 out = radial(6.3 * draw());
    const V3 side = foot + out * (girth * (0.9 + 1.4 * draw()));
    const V3 join = foot.lerp(top, 0.45 + 0.5 * draw());
    wood.limb(side, join - side, girth * (0.3 + 0.4 * draw()), 9, 7, 1, 0, 0.6, false, Landing::base);
  }
  std::swap(wood.random, grow.props);
}

// Roots that figs send down from their branches. Some have reached the ground and become props.
void Branches::hangRoots(const Limb& main, double u) {
  Wood& wood = grow_.wood;
  Random& props = grow_.props;
  const double h = p_.height;
  if (kind_.pillared && u < 0.5) {
    for (int k = 0; k < 2; k++) {
      const Node top = main.at(0.16 + 0.34 * (k + props()));
      const V3 out = radial(6.3 * props());
      V3 foot = top + out * (0.03 * h * props());
      foot.y = 0;
      growPillar(grow_, top, foot, p_.radius * (0.08 + 0.3 * square(props())));
    }
  }
  if (!kind_.banyan || u >= 0.67) return;
  const Node anchor = main.at(0.44 + 0.43 * wood.random());
  for (int k = 0; k < 4; k++) {
    const Node top = k == 0 ? anchor : main.at(0.42 + 0.57 * wood.random());
    const double drop = k == 0 ? top.y : top.y * (0.23 + wood.random() * 0.68);
    const V3 foot = top + V3{h * r() * 0.012, -drop, h * r() * 0.012};
    if (k > 0) {
      wood.limb(top, foot - top, p_.radius * 0.035, 10, 6, 1);
      continue;
    }
    // Props get thicker with age, and later roots fuse with the first one.
    const double age = props(), girth = p_.radius * (0.12 + 0.24 * age * age);
    wood.limb(foot, top - foot, girth, 10, 10, 1, 0, 0.55, false, Landing::base);
    std::swap(wood.random, props);
    Random& draw = wood.random;
    for (int q = 0; q < 1 + 2 * age; q++) {
      const V3 out = radial(6.3 * draw());
      const V3 side = foot + out * (girth * (1 + 0.7 * draw()));
      wood.limb(side, top - side, girth * (0.42 + 0.3 * draw()), 10, 7, 1, 0, 0.5, false, Landing::base);
    }
    // Thin ones run out from the foot and slip under the soil.
    for (int q = 0; q < 3; q++) {
      const V3 way = radial(2.1 * q + 1.5 * draw());
      V3 start = foot + way * (0.6 * girth);
      start.y = girth * (0.25 + 0.35 * draw());
      V3 step = way * (girth * (1.5 + 1.9 * draw()));
      step.y = -1.1 * start.y;
      wood.limb(start, step, girth * (0.13 + 0.1 * draw()), 5, 6, 2, -0.12, 0.3);
    }
    std::swap(wood.random, props);
  }
}

// --- Forks --------------------------------------------------------------------

// From where on a branch carries forks.
double Branches::forkStart(const std::optional<Scaffold::Fork>& fork) const {
  const Kind& k = kind_;
  if (fork) return fork->is_gum ? (fork->is_last ? 0.04 : k.leaders->is_full ? 0.3 : 0.36) : k.leaders->is_full ? 0.19 : 0.43;
  if (is_cherry_) return 0.66;
  if (is_sassafras_) return 0.57;
  if (k.crown && k.crown->fork_start) return *k.crown->fork_start;
  if (k.andean || k.kauri || k.brazil || k.tualang || k.guanacaste || k.jack || k.stone || k.kapok || k.grandidier || k.silk || k.fever) return 0.61;
  if (k.umbrella || k.willow || k.baobab || k.poinciana || k.black_pine) return 0.5;
  return k.oak || k.gum || k.olive || k.banyan ? 0.35 : 0.17;
}

V3 Branches::forkStep(const Branch& branch, int f, int forks, double v, double phi, double extension, const V3& anchor) {
  const Recipe& p = p_;
  const Kind& k = kind_;
  const double h = p.height, u = branch.u;
  V3 d = radial(phi) * (extension * (k.spruce ? 1 : k.narrow ? 0.42 : k.yew ? 0.66 : 0.87));
  if (k.spruce) {
    d.y = extension * (0.1 + r() * 0.18);
  } else {
    d.y = extension * (0.47 + p.lift * 0.55 + r() * 0.52);
  }
  if (k.crown) d.y *= k.crown->fork_lift;
  if (k.broadleaf) d.y *= k.broadleaf->fork + (1 - k.broadleaf->fork) * u * v;
  if (branch.is_last && !branch.stem) d.y *= 0.5;
  if (dome_) d.y *= k.crown && k.crown->flat ? 0.4 : 1 - 0.55 * dome_ * (1 - u);
  // Beeches hold their leaves in level plates with air between them.
  if (k.crown && k.crown->plates) d.y = extension * (k.crown->plates * (0.5 + r()) + 0.9 * std::pow(u, 5));
  if (k.silver_birch) d.y *= 0.89 - 0.81 * v * p.droop;
  if (k.aspen || k.birch) d.y *= 0.69;
  if (k.mountain_birch) {
    d.x += extension * 0.32;
    d.y *= 0.57 + 0.36 * v;
  }
  if (k.ginkgo) d.y *= 0.37 + 0.71 * v;
  if (k.yellowwood) d.y *= 0.68 + 0.26 * v;
  if (k.yew) d.y = h * (0.714 - 0.344 * v + 0.242 * u + 0.045 * r()) - anchor.y;
  if (is_native_ && k.spruce) d.y += extension * (0.26 * v - 0.26 + 0.24 * std::sin(8 * f + branch.a * 1.43));
  if (k.oak) d.y = extension * (0.15 + 0.68 * u + 0.54 * r() * 0.95 + 0.17 * std::sin(v * PI));
  if (k.layered || k.redwood || k.bald || k.larch || k.swiss || k.patula) d.y *= 0.29;
  if (k.larch) d.y += extension * (0.15 * u - 0.24 * p.droop * (1 - v));
  if (k.giant) d.y += extension * (0.32 * v - 0.19 * (1 - u));
  if (k.silk) d.y = h * (0.72 + u * 0.18 + 0.031 * r()) - anchor.y;
  if (k.grandidier) d.y = h * (0.916 + 0.046 * u + 0.031 * r()) - anchor.y;
  if (k.kauri || k.brazil || k.tualang || k.guanacaste)
    d.y = h * ((k.guanacaste ? 0.7 : 0.81) + u * (k.guanacaste ? 0.19 : 0.115) + 0.05 * r()) - anchor.y;
  if (k.kauri) d.y += h * (0.136 * u - 0.119 * v - 0.024);
  if (k.stone) d.y = h * (0.83 + 0.13 * u + 0.032 * r()) - anchor.y;
  if (k.kapok) d.y = h * (0.072 + 0.041 * r());
  if (k.poinciana || k.banyan) d.y = h * ((k.banyan ? 0.57 : 0.69) + u * 0.23 + 0.037 * r()) - anchor.y;
  if (k.baobab) d.y *= 1.37;
  if (k.umbrella) d.y = h * (0.93 + 0.026 * r()) - anchor.y;
  if (k.willow) d.y = extension * (0.33 + r() * 0.54);
  // Every other fork of a eucalypt arches over the branch or sags below it, which gives the leaves depth.
  if (branch.fork && branch.fork->is_gum) d.y = extension * (0.3 + 0.6 * p.lift + 0.42 * r() + (f == forks - 1 ? 0.1 : f % 2 ? 0.42 : -0.5));
  else if (branch.fork) d.y = extension * (0.68 + 0.63 * p.lift + 0.65 * r() - branch.fork->edge * (0.47 + 0.41 * v));
  if (k.swept) d.x += extension * 0.64;
  if (is_spired_ && d.y > 0) d.y *= 0.25 + 0.75 * branch.tip_scale;
  if (shell_ && !branch.fork) {
    // A steep fork would outgrow its shoots and lift one tuft over the crown.
    if (const double long_ = d.length(); long_ > 1.25 * extension) d *= 1.25 * extension / long_;
    d = shell_->trim(anchor + d, k.sea_grape || branch.stem >= 0 ? 0.84 : 0.95) - anchor;
  }
  if (shell_ && k.crown && k.crown->parasol) d.y = std::max(d.y, 0.15 * extension);
  return d;
}

void Branches::growFork(const Branch& branch, const Limb& main, int f, int forks) {
  const Recipe& p = p_;
  const Kind& k = kind_;
  const auto& scaffold = branch.fork;
  const bool is_gum = scaffold && scaffold->is_gum;
  const double u = branch.u;
  const double v = (f + 0.6 + r() * 0.31) / forks;
  // The branch that ends a leaning polylepis stem has leaves from its base.
  const double start = k.andean && branch.is_highest ? 0.08 : forkStart(scaffold), t = start + (1 - start) * v;
  const Node anchor = main.at(t);
  // The last fork goes on in the direction of the branch. The others grow to both sides.
  const double turn = is_gum       ? (f == forks - 1 ? 0.18 + 0.22 * r() : 0.52 + (1 - v) * 0.9 + 0.37 * r())
                      : is_native_ ? (f == int(p.forks) - 1 ? r() * 0.12 : 0.48 + (1 - v) * 0.82 + r() * 0.21)
                                   : 0.32 + (1 - v) * 1.19 + r() * 0.35;
  const double phi = branch.a + (f % 2 == 0 ? -1 : 1) * turn;
  const double shortest = lateral_height_ * (k.redwood || k.bald || k.larch ? 0.009 + 0.047 * (1 - u) : 0.046);
  double extension = (k.spruce    ? lateral_height_ * (0.012 + 0.096 * (1 - u))
                            : scaffold  ? std::max(lateral_height_ * 0.057, branch.length * (0.26 + 0.15 * (1 - v)))
                            : k.cypress ? lateral_height_ * (0.015 + 0.049 * (1 - u))
                                        : std::max(shortest, branch.length * (0.21 + 0.17 * (1 - v)))) *
                           branch.tip_scale * (0.98 + 0.28 * r());
  if (is_spired_ && k.spruce && f == forks - 1) extension = std::min(extension, 0.5 * branch.length);
  const V3 step = forkStep(branch, f, forks, v, phi, extension, anchor);
  const double radius = is_gum ? childCap(gumRadius(branch.radius, t, 1, p.tip_radius), f == forks - 1 ? 0.66 : 0.42)
                               : std::min(branch.radius * (0.46 - 0.26 * v), childCap(taperRadius(branch.radius, t, 1, p.tip_radius)));
  const double bend = k.willow ? 0.23 : -0.047 + r() * 0.13;
  const Limb fork = grow_.wood.limb(anchor, step, radius, 6, 7, 2, bend);
  if (k.babul || k.hingot || k.jujube) thorns(fork, phi);
  growShoots(branch, fork, f, forks, v, phi, extension, radius);
}

// Babul has two pale thorns at every node, hingot single green ones, and the jujube short wooden ones.
void Branches::thorns(const Limb& branch, double phi) {
  const bool is_babul = kind_.babul;
  const double length = p_.height * (is_babul ? 0.009 : kind_.hingot ? 0.013 : 0.006);
  for (int n = 0; n < 3; n++) {
    const Node node = branch.at(0.33 + n * 0.24);
    for (const double sign : {-1, 1}) {
      if (sign < 0 && !is_babul) continue;
      V3 spine = radial(phi + sign * (1.15 + 0.16 * r()));
      spine.y = 0.3 + 0.5 * r();
      grow_.wood.limb(node, spine * length, length * 0.052, 2, 4, 3, 0, 0, is_babul);
    }
  }
}

// --- Shoots -------------------------------------------------------------------

V3 Branches::twigStep(const Branch& branch, double v, double q, double heading, double length, const V3& origin) {
  const Recipe& p = p_;
  const Kind& k = kind_;
  const double h = p.height, u = branch.u;
  V3 d = radial(heading) * (length * (k.narrow ? 0.56 : 1));
  d.y = length * (0.48 + 0.8 * r() - p.droop * 1.8) * (k.layered || k.umbrella ? 0.38 : 1);
  if (is_native_) {
    d.y *= 0.73;
    d.y += length * (0.21 * q - (grow_.leaves.profile.pine ? 0 : 0.19));
  }
  if (is_native_ && p.species == "Rimu") {
    d *= 0.62;
    d.y = -length * p.droop * (0.72 + 0.83 * q + 0.32 * v);
  }
  if (is_native_ && p.species == "Western Redcedar") d.y -= length * p.droop * (0.87 - 0.54 * v);
  if (is_native_ && p.species == "Alaska Yellow Cedar") {
    // Limp sprays hang from the branches like a curtain.
    d *= 0.7;
    d.y = -length * (0.9 + 0.5 * v);
  }
  if (k.patula) d.y = -h * p.droop * (0.026 + 0.134 * grow_.wood.random()) * (1 - 0.77 * u);
  if (is_norway_) d.y -= length * (0.77 - 0.61 * v);
  if (k.deodar) d.y -= length * (0.36 + v * 0.47);
  if (k.black_pine) d.x += length * 0.51;
  if (k.tualang || k.guanacaste || k.grandidier || k.silk || k.stone || k.kapok) d.y *= 0.47;
  if (k.yew || k.kauri || k.yellowwood) d.y *= 0.44 + 0.37 * u;
  if (k.cypress) {
    d *= 0.52;
    d.y += length * 0.435;
  }
  if (k.larch) d.y = length * (0.31 - p.droop * (1.85 - 1.73 * v) + r() * 0.41);
  if (k.silver_birch) {
    d *= 0.68;
    d.y = length * (0.39 * u + 0.47 * r() - p.droop * (0.46 + 2.48 * v * q));
  }
  if (k.paper_birch || k.himalayan) d.y -= length * p.droop * 0.31 * v;
  if (k.aspen) d.y -= length * 0.16;
  if (k.mountain_birch) {
    d.x += length * 0.38;
    d.y += length * 0.47 * q;
  }
  if (k.broadleaf) d.y += length * k.broadleaf->tip * (0.38 + 0.62 * v) * (1 - 0.63 * u);
  if (branch.fork && branch.fork->is_gum) d.y = -length * (0.25 + 0.83 * p.droop + 0.29 * r());
  if (k.chain) d.y -= 0.3 * length;
  if (k.crown && k.crown->plates) d.y = length * (k.crown->plates * (0.4 + 1.6 * r()) + 0.6 * std::pow(u, 5));
  if (k.bald || k.redwood) d.y -= length * (0.31 - 0.21 * q);
  if (k.dawn) d.y = length * (0.56 * q - 0.9 * p.droop + 0.17 * u + 0.68 * r());
  if (k.giant) d.y += length * (0.48 * q - 0.55 * (1 - u));
  if (k.oak) d.y += length * (u * 0.39 - 0.175);
  if (k.jujube || k.hingot) d.y -= std::min(origin.y * 0.6, h * p.droop * (0.035 + grow_.wood.random() * 0.15) * (1 - u)) * (k.hingot ? 0.35 : 1);
  if (k.swept) d.x += length * 0.64;
  if (k.willow) {
    d.y = -std::min(origin.y * 0.91, h * p.droop * (0.17 + 0.4 * grow_.wood.random()) * (0.5 + 0.52 * q));
    if (k.ghaf) d.y *= 0.28;
    else if (k.crown && k.crown->curtain) d.y *= k.crown->curtain;
    d.x *= 0.48;
    d.z *= 0.48;
  }
  if (shell_ && !branch.fork && !k.willow) d = shell_->trim(d + origin, k.sea_grape || branch.stem >= 0 ? 0.88 : 1) - origin;
  if (shell_ && k.crown && k.crown->parasol) d.y = std::max(d.y, 0.0);
  return d;
}

void Branches::growShoots(const Branch& branch, const Limb& fork, int f, int forks, double v, double phi, double extension, double radius) {
  const Recipe& p = p_;
  const Kind& k = kind_;
  Wood& wood = grow_.wood;
  Foliage& leaves = grow_.leaves;
  const double u = branch.u, h = p.height;
  const bool is_gum = branch.fork && branch.fork->is_gum, is_pine = leaves.profile.pine.has_value();
  const V3 cluster = fork.at(0.59);
  const double light = 0.68 + 0.39 * wood.random() + 0.27 * u;
  const int shoots = shootsPerFork(k);
  // Shoots stand far apart on the long outer forks of a tall conifer. Without needles on the wood between them the last
  // ones would float beside the crown.
  if (is_spired_ && k.spruce && f >= forks - 2 && extension > 1.1 * shoots * leaves.shootLength()) {
    const Random saved_wood = wood.random, saved_leaves = leaves.random;
    wood.random = Random(p.seed + 71993.0 * (branch.i + 1) + 577 * f);
    leaves.random = Random(p.seed + 72911.0 * (branch.i + 1) + 577 * f);
    leaves.spray(fork, cluster, light, 0.9, 0.04, 0.9 * branch.tip_scale);
    wood.random = saved_wood;
    leaves.random = saved_leaves;
  }
  if (leaves.is_mixed && !leaves.is_fruit) leaves.flowers(fork, cluster, light + 0.18);

  // Taller trees get more shoots. These come last and have streams of their own, so that the others stay as they
  // are when one is added.
  const double seed = p.seed + 104729.0 * (branch.i + 1) + 4441.0 * (f + 1);
  const int extra = response_.buds ? int(shoots * response_.buds + Random(uint32_t(int64_t(seed)) ^ 0x52ca2b)()) : 0;
  const Random saved_wood = wood.random, saved_leaves = leaves.random;
  Random after_wood = saved_wood, after_leaves = saved_leaves;
  for (int m = 0; m < shoots + extra; m++) {
    const bool is_added = m >= shoots;
    if (m == shoots) {
      after_wood = wood.random;
      after_leaves = leaves.random;
    }
    const int slot = is_added ? int(std::fmod((m - shoots) * (shoots == 5 ? 2 : 5) + seed, shoots)) : m;
    if (is_added) {
      const double bud = seed + 199 * (m + 1);
      wood.random = Random(bud);
      leaves.random = Random(bud + 893);
    }
    // The candles of a pine come from buds near the end of a year's growth.
    const double along = (slot + (is_added ? 0.39 : 0.88) + r() * 0.115) / shoots;
    const double q = is_gum                  ? 0.43 + 0.56 * along
                     : is_native_ && is_pine ? (m == shoots - 1 ? 1 : 0.38 * along + 0.62 * (slot / 2 + (is_added ? 0.34 : 0.76)) / std::ceil(shoots / 2.0))
                                             : along;
    const Node origin = fork.at(q);
    const double turn = is_native_ ? (m == shoots - 1 ? r() * 0.12 : 0.62 + 0.46 * (1 - q) + r() * 0.25) : 1.2 + r() * 0.95;
    const double heading = phi + (m % 2 ? -1 : 1) * turn;
    const double length = is_gum ? std::min(0.3 + 0.032 * h, 0.16 + 0.42 * extension) * (0.82 + 0.33 * r())
                                 : (0.029 * lateral_height_ + 0.28 * extension) * (1 + 0.42 * r()) *
                                       (k.spruce                            ? 0.18 + 0.69 * (1 - u)
                                        : k.cypress                         ? 0.44
                                        : k.redwood || k.bald || k.larch    ? 0.21 + 0.71 * (1 - u)
                                                                            : branch.tip_scale);
    const V3 step = twigStep(branch, v, q, heading, length, origin);
    // A shoot with leaves to its very end has a wooden tip instead of a point.
    const double wanted = std::max(leaves.conifer ? 0.009 * std::min(1.0, h / 13) : 0.0011 * leaves.scale, branch.radius * 0.061);
    const double thickness = is_gum ? std::min(0.002 + 0.005 * std::min(1.0, length), gumRadius(radius, q, 2, p.tip_radius) * (is_added ? 0.24 : 0.36))
                                    : std::min(wanted, childCap(taperRadius(radius, q, 2, p.tip_radius)));
    const Limb shoot = wood.limb(origin, step, thickness, k.willow || k.silver_birch ? 8 : 3, 3, 3,
                                 k.willow ? 0.024 : k.silver_birch ? 0.21 : is_native_ ? -0.055 : 0.16, leaves.conifer ? 0.49 : 0);
    // Pioneers with a parasol of leaves have them at the last two shoots only.
    if (k.crown && k.crown->parasol && m < shoots - 2) continue;
    dress(branch, shoot, cluster, light, heading, m);
  }
  if (extra) {
    wood.random = after_wood;
    leaves.random = after_leaves;
  }
}

// Leaves, flowers and fruit of one shoot.
void Branches::dress(const Branch& branch, const Limb& shoot, const V3& cluster, double light, double heading, int m) {
  const Recipe& p = p_;
  Foliage& leaves = grow_.leaves;
  const int parasol = kind_.crown ? kind_.crown->parasol : 0;
  if (is_trumpet_ || parasol) {
    // Large shields around the end of the shoot.
    const V3 tip = shoot.points.back();
    const double phase = leaves.random() * 2 * PI;
    const int count = int(rounded((parasol ? parasol : 6) * p.density * response_.spacing));
    for (int n = 0; n < count; n++) {
      const double a = phase + 2.4 * n;
      const V3 axis = (radial(a) + up * (0.73 - 0.24 * n + j() * 0.18 - (kind_.crown ? kind_.crown->sag : 0))).normalized();
      leaves.blade(tip, axis, radial(a + PI / 2), leaves.scale * p.leaf_size * (1.69 + 0.28 * j()), cluster, light);
    }
  } else if (branch.fork && branch.fork->is_gum) {
    const bool flowering = p.organ == "flower" && p.organ_density > 0;
    leaves.spray(shoot, cluster, light, 1.22, leaves.gum_scale && !flowering ? 0.24 : 0.61);
  } else {
    const double number = leaves.profile.tipSpray ? 0.59 : kind_.willow ? 1.86 : p.shape == "redbud" ? 0.32 : 1;
    leaves.spray(shoot, cluster, light, number * (0.4 + 0.6 * branch.tip_scale), 0, branch.tip_scale);
  }
  if (leaves.is_fruit && !is_cannonball_ && leaves.random() < p.density * fruit_rate_) {
    const V3 top = shoot.at(0.63 + 0.3 * leaves.random());
    const double size = p.leaf_size * leaves.scale * (1.04 + 0.14 * j());
    const V3 dir = V3{0.1 * j(), -1, 0.12 * j()}.normalized();
    const double az = leaves.random() * PI;
    for (const double angle : {az, az + PI / 2}) leaves.blade(top, dir, radial(angle), size, cluster, light + 0.42, 0.49, true);
  }
  if (const Row* flower = leaves.blossoms)
    leaves.heads(shoot, flower->number("per"), flower->number("along.0", 0.88), flower->number("along.1", 1), cluster);
  if (kind_.babul && p.shape == "wattle" && leaves.has_plumes) {
    if (p.density && leaves.random() < 0.38 * p.density) {
      const double size = p.height * response_.blade * 0.0065 * (1 + 0.24 * j());
      const V3 dir = (radial(heading) + up * 0.75).normalized();
      for (int k = 0; k < (is_detailed_ ? 1 : 2); k++)
        leaves.blade(shoot.points.back(), dir, radial(heading + PI / 2).turned(dir, k * PI / 2), size, cluster, light + 0.42, 0.34, true);
    }
  } else if (leaves.has_plumes && leaves.random() < (p.shape == "silk" ? 0.72 : 0.95)) {
    leaves.plume(shoot.points.back(), cluster, light + 0.42);
  }
  if (leaves.organ == "redbud" || (leaves.organ == "raceme" && m % 2 == 0)) leaves.flowers(shoot, cluster, light + 0.2);
}

}  // namespace treegen
