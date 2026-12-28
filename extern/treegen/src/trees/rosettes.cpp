// Araucarias with their storeys of scaly branches, and trees that carry sword leaves at the ends of thick arms: the
// dragon tree, the quiver tree, the Joshua tree and the cabbage tree. Ported from grow.js.
#include <algorithm>

#include "../plants/surfaces.hpp"
#include "crowns.hpp"

namespace treegen {

namespace {

// Five branches at the same height, every one covered with leaves all around.
void growMonkeyPuzzle(Grower& grow, const Limb& trunk, int i, double offset, double u) {
  const Recipe& p = grow.p;
  const double h = p.height;
  const int tier = i / 5;
  const double t = (tier + 0.32) / std::ceil(p.branches / 5);
  const double a = offset + i * 2 * PI / 5 + tier * 0.54 + grow.r() * p.irregularity * 0.24;
  const Node base = trunk.at(p.start + (0.99 - p.start) * t);
  const double reach = h * p.spread * (1 - std::pow(t, 2.37)) * (0.98 + 0.134 * grow.r());
  V3 delta = radial(a) * reach;
  delta.y = reach * (p.lift - 0.49 + 0.35 * u - p.droop * 0.4);
  if (grow.kind.swept) delta.x += reach * 0.51;
  const Limb main = grow.wood.limb(base, delta, p.radius * (0.19 - 0.11 * u), 21, 8, 1, -0.22);
  grow.leaves.scales(main, 0.93);
  for (int k = 0; k < int(p.forks); k++) {
    const Node start = main.at(0.23 + 0.72 * k / p.forks);
    V3 step = radial(a + (k % 2 ? -1 : 1) * (0.993 + 0.27 * grow.r()));
    step = (step + up * (0.42 + p.lift + 0.34 * grow.r())) * (h * (0.044 + 0.068 * (1 - u)));
    const Limb tip = grow.wood.limb(start, step, p.radius * 0.065, 8, 5, 2, -0.19);
    grow.leaves.scales(tip, 0.93 + 0.17 * grow.wood.random());
  }
}

// Repeated forks with dense rosettes at their ends make the dome of a dragon tree.
void growDragonFork(Grower& grow, const Node& origin, double angle, int depth, int count, double radius, double u) {
  const Recipe& p = grow.p;
  V3 dir = radial(angle) * (p.height * p.spread * (depth == 0 ? 0.21 : 0.095));
  dir.y = p.height * (0.057 + 0.016 * grow.r() + 0.009 * u);
  const Node tip = grow.wood.limb(origin, dir, radius, 4, 6, 2, -0.065, 0.68).end();
  if (count > 1) {
    const int left = count / 2;
    growDragonFork(grow, tip, angle - 0.99 + grow.r() * 0.55, depth + 1, left, radius * 0.68, u);
    growDragonFork(grow, tip, angle + 0.99 + grow.r() * 0.55, depth + 1, count - left, radius * 0.68, u);
    return;
  }
  const int blades = int(rounded((grow.kind.crown && grow.kind.crown->rosette ? grow.kind.crown->rosette : 38) * p.density));
  const double phase = grow.leaves.random() * 2 * PI;
  for (int k = 0; k < blades; k++) {
    const double v = double(k) / blades, az = k * 2.4 + phase, tilt = (1 - v) * 1.837 + p.droop + 0.16 * grow.j();
    const V3 direction = radial(az) * std::sin(tilt) + up * std::cos(tilt);
    grow.leaves.blade(tip, direction, radial(az + PI / 2), grow.leaves.scale * p.leaf_size * (2.12 + 0.46 * grow.j()), tip, 0.72 + v * 0.54);
  }
}

void growDragonBranch(Grower& grow, const Node& base, double a, double u) {
  const Recipe& p = grow.p;
  const double reach = p.height * p.spread * (1 - 0.794 * u) * (0.704 + 0.094 * grow.r() * p.irregularity);
  V3 delta = radial(a) * reach;
  // Cabbage trees carry a few large leaves at the end of each upright branch.
  const bool is_upright = grow.kind.crown && grow.kind.crown->rosette;
  delta.y = p.height * (is_upright ? 0.58 + 0.22 * u : 0.418 + 0.384 * std::pow(u, 0.913) + (p.lift - 0.5) * 0.24) - base.y;
  if (grow.kind.swept) delta.x += reach * 0.52;
  const Node end = grow.wood.limb(base, delta, p.radius * (0.49 - 0.24 * u), 9, 10, 1, -0.084, 0.64).end();
  for (const double sign : {-1, 1}) growDragonFork(grow, end, a + sign * 1.12, 0, int(p.forks), p.radius * 0.21, u);
}

// The arms of a quiver tree split in two, again and again.
void growAloeFork(Grower& grow, const Node& start, double a, double span, double radius, int depth) {
  const Recipe& p = grow.p;
  V3 step = radial(a) * (p.height * p.spread * span);
  step.y = p.height * (0.101 + 0.022 * grow.r() + 0.07 * p.lift) * (0.814 + 0.16 * depth);
  const Node end = grow.wood.limb(start, step, radius, 5, 7, 1, -0.074, 0.67).end();
  if (depth == 0) return grow.leaves.rosette(end, 0.24, a);
  for (const double sign : {-1, 1}) growAloeFork(grow, end, a + sign * (0.97 + 0.27 * grow.r()), span * 0.612, radius * 0.72, depth - 1);
}

void growYuccaArm(Grower& grow, const Node& base, double a, double u) {
  const Recipe& p = grow.p;
  const double h = p.height;
  const bool is_cabbage = grow.kind.cabbage;
  const double span = h * p.spread * (1.15 - 0.82 * u) * (0.88 + 0.33 * grow.r());
  V3 delta = radial(a) * span;
  delta.y = h * ((is_cabbage ? 0.15 : 0.053) + p.lift * 0.19 + 0.089 * grow.r());
  if (grow.kind.swept) delta.x += span * 0.43;
  const Limb arm = grow.wood.limb(base, delta, p.radius * (is_cabbage ? 0.497 : 0.655), 9, 9, 1, is_cabbage ? -0.093 : -0.17, 0.78);
  const int count = 1 + int(grow.wood.random() * p.forks * 0.72);
  for (int k = 0; k < count; k++) {
    const Node start = arm.at(1 - double(k) / count * 0.73);
    const double angle = a + k * 2.4;
    V3 step = radial(angle) * (h * (0.044 + 0.1 * grow.wood.random()));
    step.y = h * (0.098 + (is_cabbage ? 0.109 : 0.17) * grow.wood.random());
    grow.leaves.rosette(grow.wood.limb(start, step, p.radius * (is_cabbage ? 0.298 : 0.417), 6, 7, 2, -0.09, 0.77).end(), 0.29, angle);
  }
}

}  // namespace

// Norfolk pines have flat sprays at even distances. Paraná pines stand on a long bare trunk and bend their arms up
// into a shallow crown.
void growAraucaria(Grower& grow, const Limb& trunk, int i, double offset, double u) {
  if (grow.kind.puzzle) return growMonkeyPuzzle(grow, trunk, i, offset, u);
  const Recipe& p = grow.p;
  const double h = p.height;
  const bool is_parana = grow.kind.parana;
  const int tier = i / 5;
  const double t = (tier + 0.48 + grow.r() * (is_parana ? 0.35 : 0.1)) / std::ceil(p.branches / 5);
  const double a = offset + i * 2 * PI / 5 + tier * 0.69 + grow.r() * p.irregularity * 0.58;
  const Node start = trunk.at(p.start + (0.995 - p.start) * t);
  const double span = h * p.spread * (is_parana ? 1.13 - 0.85 * t : std::pow(1 - t, 0.74)) * (1 + 0.09 * grow.r());
  V3 step = radial(a) * span;
  step.y = is_parana ? (h * (0.831 + t * 0.1) - start.y) * (0.52 + p.lift) : span * (p.lift - 0.34 + 0.11 * grow.r());
  if (grow.kind.swept) step.x += span * 0.45;
  const Limb arm = grow.wood.limb(start, step, p.radius * (is_parana ? 0.32 : 0.19) * (1 - 0.64 * t), 15, 8, 1, is_parana ? -0.132 : -0.067);
  for (int k = 0; k < int(p.forks); k++) {
    const double f = (k + 0.72) / p.forks;
    const Node origin = arm.at(is_parana ? 0.54 + 0.46 * f : f);
    for (const double sign : {-1, 1}) {
      const double reach = is_parana ? h * (0.04 + 0.092 * (1 - f)) : span * (0.31 - 0.21 * f) + h * 0.012;
      V3 delta = radial(a + sign * (0.51 + 0.69 * (1 - f) + 0.12 * grow.r())) * reach;
      delta.y = is_parana ? h * (0.052 + t * 0.01 + 0.029 * grow.r()) + (arm.points.back().y - origin.y) * 0.59
                          : reach * (0.13 - p.droop * 0.61 + 0.33 * grow.r());
      const Limb line = grow.wood.limb(origin, delta, p.radius * (is_parana ? 0.057 : 0.036), 5, 4, 2, is_parana ? -0.12 : 0.085);
      if (!is_parana) {
        grow.leaves.spray(line, origin, 0.78 + 0.32 * f, 1.15 - 0.4 * t);
        continue;
      }
      // The lower parts of old arms are bare. The leaves sit on spreading shoots at their ends.
      for (const int turn : {-1, 0, 1}) {
        V3 twig = radial(a + sign * 0.86 + turn * 1.17 + grow.r() * 0.32);
        twig *= h * (0.041 + 0.016 * grow.r());
        twig.y = h * (0.025 + 0.015 * grow.r());
        const Limb tip = grow.wood.limb(line.at(turn == 0 ? 1 : 0.7), twig, p.radius * 0.022, 3, 3, 3, -0.095);
        if (grow.leaves.conifer) grow.leaves.spray(tip, tip[0], 0.82 + 0.36 * f);
        else grow.leaves.scales(tip, 0.82 + 0.36 * f);
      }
    }
  }
}

void growRosetteArm(Grower& grow, const Limb& trunk, double a, double u) {
  const Recipe& p = grow.p;
  if (grow.kind.quiver) growAloeFork(grow, trunk.at(p.start + (1 - p.start) * u), a, 0.503 * (1 - 0.75 * u), p.radius * (0.41 - 0.12 * u), p.forks >= 6 ? 3 : 2);
  else if (grow.kind.joshua) growYuccaArm(grow, trunk.at(p.start + (0.994 - p.start) * u), a, u);
  else growDragonBranch(grow, trunk.at(p.start + (0.986 - p.start) * u), a, u);
}

void growOffset(Grower& grow, const Limb& trunk, int i, double a, double u) {
  if (i) growYuccaArm(grow, trunk.at(0.62 + 0.2 * u), a, 0.7 * u);
}

}  // namespace treegen
