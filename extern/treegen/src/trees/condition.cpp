#include "condition.hpp"

#include <cmath>

#include "../table.hpp"

namespace treegen {

namespace {

void conditionShape(Recipe& p) {
  if (p.habit == "winter") p.density = 0;
  if (p.habit == "dead") {
    p.density = 0;
    p.forks = std::max(3.0, p.forks - 3);
    p.bend *= 1.29;
    p.twist *= 1.33;
  }
  if (p.habit == "charred") {
    p.density = 0;
    p.forks = 3;
    p.radius *= 0.91;
  }
  if (p.habit == "lightning") {
    p.density *= 0.55;
    p.lean -= 0.065;
  }
  if (p.habit == "storm") {
    p.lean += 0.19;
    p.droop += 0.21;
    p.density *= 0.62;
  }
  if (p.habit == "snow") p.droop += 0.13;
  if (p.habit == "moss") p.flare *= 1.17;
  if (p.habit == "pollarded") {
    p.start = 0.58;
    p.branches = std::max(5.0, rounded(p.branches * 0.48));
  }
  if (p.habit == "pruned") {
    p.start = std::max(0.43, p.start);
    p.spread *= 0.8;
    p.irregularity *= 0.19;
    p.twist *= 0.75;
    p.density *= 1.21;
  }
  if (p.habit == "uprooted") {
    p.density *= 0.59;
    p.flare *= 1.4;
  }
}

}  // namespace

Recipe specimenOf(const Recipe& recipe) {
  Recipe p = recipe;
  if (p.habit == "sapling") {
    p.height *= 0.63;
    p.radius *= 0.38;
    p.bend *= 0.48;
    p.spread *= 0.68;
    p.flare *= 0.4;
    p.lift = std::min(1.0, p.lift + 0.16);
    p.branches = std::max(5.0, rounded(p.branches * 0.58));
    p.forks = std::max(3.0, p.forks - 2);
    p.leaf_size *= 1.15;
  } else if (p.habit == "old") {
    p.radius *= 1.43;
    p.spread *= 1.14;
    p.bend *= 1.36;
    p.twist *= 1.22;
    p.flare *= 1.35;
    p.density *= 0.78;
    p.irregularity = std::max(0.82, p.irregularity);
  } else if (p.habit == "windswept") {
    if (p.species == "Monterey Cypress") p.coastal_exposure = std::min(1.0, p.coastal_exposure.value_or(0) * 1.18);
    else p.lean += 0.23;
    p.lift *= 0.68;
    p.irregularity *= 1.3;
  }
  if (plantKind(p.species).empty()) conditionShape(p);
  if (tables::shrubs(p.species)) {
    if (p.variant == "compact") p.height *= 0.79;
    if (p.variant == "spreading") p.height *= 0.84;
    if (p.species == "Bigleaf Hydrangea") p.leaf_size *= 1.85;
    if (p.species == "King Protea") p.leaf_size *= 1.42;
  }
  return p;
}

Recipe weathered(const Recipe& recipe) {
  Recipe p = recipe;
  if (p.habit == "dead") {
    p.bark = "#897b66";
    p.weathering = 0.97;
    p.scars = 1;
    p.lichen = 0.66;
    p.roughness = 0.95;
  } else if (p.habit == "charred") {
    p.bark = "#342e2b";
    p.bark_type = "plate";
    p.weathering = 0.09;
    p.lichen = 0;
    p.scars = 0.81;
    p.ridges = 1.88;
    p.roughness = 0.97;
  } else if (p.habit == "moss") {
    p.lichen = p.weathering = 1;
    p.roughness = 0.91;
  } else if (p.habit == "snow") {
    p.leaf = "#e7edf3";
    p.tips = "#f7fcff";
    p.bark = "#c9c9c2";
    p.roughness = 0.93;
  }
  return p;
}

// A scar of lightning runs down the front of the trunk. Storms favour one side.
bool isBroken(std::string_view habit, double u, double angle, double rank) {
  if (habit == "dead") return rank < 0.51;
  if (habit == "charred") return rank < 0.75;
  if (habit == "lightning") return u > 0.74 || std::sin(angle) > 0.51;
  if (habit == "storm") return std::cos(angle) > 0.22 || u > 0.91;
  return false;
}

// Snow gathers on what faces up, moss on low branches in the shade.
void deposit(const Recipe& p, Mesh& mesh, bool is_foliage, const std::vector<Cap>& caps) {
  const bool is_snow = p.habit == "snow";
  if (!is_snow && (is_foliage || p.habit != "moss")) return;
  const double h = p.height;
  const auto cover = [&](size_t i, bool is_cut) {
    const V3 at = mesh.position(i), n = mesh.normal(i), colour = mesh.colour(i);
    // Cut wood has its snow and moss in the picture. Snow only piles up on it.
    if (is_cut && !(is_snow && n.y > 0.35)) return;
    const double x = at.x / h, y = at.y / h, z = at.z / h;
    const double grain = std::sin(67 * x + 19 * z + std::sin(47 * y)) * std::cos(36 * z + 8 * y) + 0.38 * std::sin(145 * z + 39 * x);
    const double mask = is_snow ? clamp((n.y + (is_foliage ? 0.09 : -0.24) + 0.26 * grain) * 2.6)
                                : clamp(0.68 - y * 1.23 + 0.57 * n.y + 0.72 * grain + 0.24 * n.z);
    const double thickness = mask * (is_snow ? 0.0031 : 0.0018) * h;
    if (y > 0.002) mesh.setPosition(i, at + V3{n.x, std::max(0.0, n.y), n.z} * thickness);
    if (is_cut) return;
    const double fade = 1 - mask, light = clamp(0.84 + grain * 0.13 + 0.22 * y);
    if (is_snow) {
      const double tint = mask * light * (is_foliage ? 0.94 : 1.31);
      mesh.setColour(i, {fade * colour.x * (is_foliage ? 0.095 : 0.28) + tint, fade * colour.y * 0.21 + tint,
                         fade * colour.z * (is_foliage ? 0.06 : 0.145) + tint * 1.07});
    } else {
      mesh.setColour(i, {fade * colour.x + mask * 0.51, fade * colour.y + mask * light * 1.55, fade * colour.z + mask * 0.29});
    }
  };
  const size_t sides_end = caps.empty() ? mesh.corners() : caps[0].first;
  // The middle of a cut moves as far as its rim, below any snow of its own.
  std::vector<V3> before;
  for (size_t i = sides_end; i < mesh.corners(); i++) before.push_back(mesh.position(i));
  for (size_t i = 0; i < sides_end; i++) cover(i, false);
  for (const Cap& cap : caps) {
    // An end has a normal of its own, but shares the rim that has just moved.
    V3 shift;
    for (uint32_t s = 0; s <= uint32_t(cap.sides); s++) {
      cover(cap.first + s, cap.is_cut);
      const V3 moved = mesh.position(cap.rim + s);
      shift += moved - before[cap.first + s - sides_end];
      mesh.setPosition(cap.first + s, moved);
    }
    if (!cap.is_cut) continue;
    const uint32_t middle = cap.first + uint32_t(cap.sides) + 1;
    cover(middle, true);
    mesh.setPosition(middle, mesh.position(middle) + shift * (1.0 / (cap.sides + 1)));
  }
}

// Turns the whole skeleton with its roots. Branches that touch the soil are pressed flat, or most of the crown
// would lie below it.
void topple(const Recipe& p, Mesh& mesh) {
  const double c = std::cos(-1.32), s = std::sin(-1.32);
  const double lift = std::max(0.075 * p.height, 1.35 * p.radius), low = 0.015 * p.height;
  for (size_t i = 0; i < mesh.corners(); i++) {
    const V3 at = mesh.position(i), n = mesh.normal(i);
    const double ground = at.x * s + at.y * c + lift;
    mesh.setPosition(i, {at.x * c - at.y * s, ground < low ? low * std::exp(ground / low - 1) : ground, at.z});
    mesh.setNormal(i, {n.x * c - n.y * s, n.x * s + n.y * c, n.z});
  }
}

}  // namespace treegen
