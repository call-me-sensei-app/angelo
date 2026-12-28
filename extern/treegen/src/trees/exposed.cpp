// Branches that wind, saw and storm have shaped. Ported from monterey.js and from the loop over branches in grow.js.
#include <algorithm>

#include "../plants/surfaces.hpp"
#include "crowns.hpp"

namespace treegen {

// The wind of the coast has pruned this tree all its life. The order of branches and random numbers stays the same
// however exposed it is.
void growMontereyBranch(Grower& grow, const Limb& trunk, double angle, double u) {
  const Recipe& p = grow.p;
  const V3& wind = *grow.kind.coast;
  const double h = p.height, exposure = p.coastal_exposure.value_or(0);
  const Node base = trunk.at(p.start + u * (0.97 - p.start));
  const V3 heading = radial(angle);
  const double windward = std::max(0.0, -heading.dot(wind)), damage = exposure * windward * (1.15 - 0.4 * u);
  const double width = h * p.spread * (0.67 + 0.37 * exposure) * (1 - 0.68 * u);
  const double reach = width * (0.82 + p.irregularity * 0.28 * grow.r()) * (1 - 0.58 * damage);
  V3 arm = heading * reach + wind * (width * exposure * (0.44 - 0.32 * windward));
  const double crown = h * (0.54 + 0.41 * u - exposure * (0.045 + 0.16 * u) + 0.065 * grow.r());
  arm.y = std::max(0.04 * h, (crown - base.y) * (0.31 + 0.72 * p.lift) * (1 - 0.54 * damage));
  const double radius = p.radius * (0.58 - 0.42 * u), arch = 0.08 * grow.r() - 0.085;
  const Limb scaffold = grow.wood.limb(base, arm, radius, 16, p.isCloseup() ? 26 : 16, 1, arch, 0.09);
  for (int f = 0; f < int(p.forks); f++) {
    const double t = (f + 0.52 + 0.32 * grow.r()) / p.forks;
    const Node start = scaffold.at(0.36 + 0.63 * t);
    const double a = angle + (f % 2 ? 1 : -1) * (1.28 - 0.74 * t + 0.4 * grow.r());
    V3 branch = radial(a);
    const double burn = damage + exposure * std::max(0.0, -wind.dot(branch)) * 0.23;
    const double vigour = clamp(1.3 - 1.58 * burn + 0.22 * grow.r());
    const double length = h * p.spread * (0.21 + 0.13 * grow.r()) * (0.52 + 0.48 * vigour);
    branch = branch * length + wind * (exposure * length * 0.74);
    branch.y = (crown - start.y + 0.05 * h * grow.r()) * (0.38 + 0.57 * vigour);
    const Limb fork = grow.wood.limb(start, branch, radius * (0.49 - t * 0.32), 8, 8, 2, 0.13 * grow.r());
    const V3 cluster = fork.at(0.75);
    const double tint = 0.72 + 0.36 * u + 0.18 * grow.r();
    // The outer sprays make flat, broken pads. Toward the wind only bare wood is left.
    for (int k = 0; k < 9; k++) {
      const Node anchor = fork.at(0.41 + (k + 0.55 + 0.3 * grow.r()) * 0.065);
      const V3 out = radial(a + 2.4 * k + grow.r() * 0.49);
      const double span = h * (0.067 + 0.032 * grow.r()) * (0.22 + 0.78 * vigour);
      V3 shoot = out * span + wind * (span * exposure * 0.52);
      shoot.y = span * (0.55 + grow.r() * 0.63 - 0.32 * exposure);
      grow.leaves.spray(grow.wood.limb(anchor, shoot, radius * 0.053, 4, 3, 3, 0.08), cluster, tint, vigour * 1.14);
    }
  }
}

// Cut back to a fist again and again, with a broom of young shoots on it.
void growPollard(Grower& grow, const Limb& trunk, double a, double u) {
  const double h = grow.p.height, radius = grow.p.radius;
  const V3 step = radial(a) * (h * (0.12 + 0.147 * u)) + up * (h * (0.14 + 0.07 * grow.r()));
  const Node tip = grow.wood.limb(trunk.at(0.75 + 0.239 * u), step, radius * 0.51, 9, 12, 1, -0.041, 0.69).end();
  for (int q = 0; q < 6; q++) {
    V3 delta = radial(a + q * 2.39996) * (h * (0.044 + 0.066 * grow.wood.random()));
    delta.y = h * (0.132 + 0.164 * grow.wood.random());
    const Limb shoot = grow.wood.limb(tip, delta, radius * 0.13, 7, 6, 2, 0.045);
    grow.leaves.spray(shoot, tip, 1.07, 2.44);
    for (int k = 0; k < 4; k++) {
      const V3 out = radial(k * 2.4 + a) * (0.045 * h) + up * (0.051 * h);
      grow.leaves.spray(grow.wood.limb(shoot.at(0.42 + k * 0.146), out, 0.037 * radius, 4, 4, 3), tip, 1.05, 0.93);
    }
  }
}

// What is left of a branch that broke off, with splinters.
void growStump(Grower& grow, const Limb& trunk, double a, double u) {
  const Recipe& p = grow.p;
  Wood& wood = grow.wood;
  V3 delta = radial(a) * (p.height * p.spread * (0.081 + 0.317 * wood.random()) * (1 - 0.59 * u));
  delta.y = p.height * (0.018 + 0.091 * wood.random());
  const double radius = p.radius * (0.46 - 0.33 * u);
  const Limb broken = wood.limb(trunk.at(p.start + (1 - p.start) * u), delta, radius, 8, 10, 1, 0.024, 0.49);
  for (int k = 0; k < 4; k++) {
    const V3 splinter = delta.normalized() * (radius * (0.72 + 1.95 * wood.random())) + radial(k * 1.57) * (radius * 0.41);
    wood.limb(broken.at(0.964), splinter, radius * 0.168, 3, 4, 2);
    wood.splinter();
  }
}

}  // namespace treegen
