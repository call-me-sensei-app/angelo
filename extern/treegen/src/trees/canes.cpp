// Shrubs that send up canes from a shallow root: serviceberry, ninebark, elderberry, chokeberry, winterberry and
// sumac. Ported from plants/woody-shoots.js.
#include <algorithm>

#include "crowns.hpp"

namespace treegen {

namespace {

constexpr double turn = 2.39996;

V3 ray(double a, double r = 1, double y = 0) { return {std::cos(a) * r, y, std::sin(a) * r}; }

class Cane {
 public:
  explicit Cane(Grower& grow)
      : grow_(grow),
        p_(grow.p),
        is_elder_(p_.species == "American Elderberry"),
        is_service_(p_.species == "Serviceberry"),
        is_sumac_(p_.species == "Staghorn Sumac"),
        is_bare_(p_.species == "Winterberry"),
        is_choke_(p_.species == "Black Chokeberry"),
        is_ninebark_(p_.species == "Common Ninebark") {}
  void grow(const Limb& trunk, int i, double a);

 private:
  void head(const Limb& path, double t, double angle);
  void dress(const Limb& path, double angle);
  double r() { return grow_.r(); }
  double j() { return grow_.j(); }

  Grower& grow_;
  const Recipe& p_;
  bool is_elder_, is_service_, is_sumac_, is_bare_, is_choke_, is_ninebark_;
};

// A cluster of flowers or fruit.
void Cane::head(const Limb& path, double t, double angle) {
  V3 axis = ray(angle, 0.13, 1);
  if (is_service_) {
    // Racemes crowd every spur of the twig while the leaves unfold.
    const double length = p_.height * 0.029 * (1 + 0.13 * j());
    for (int k = 0; k < 5; k++) {
      const double az = angle + k * turn;
      const V3 dir = ray(az, 1, 0.45 - 0.3 * k).normalized(), across = ray(az + PI / 2),
               base = path.at(t * (1 - 0.18 * k));
      if (!p_.isCloseup())
        grow_.leaves.blade(base, dir, across.cross(dir), length * (1 - 0.06 * k), path[0], 2.3, 0.5, true, 0);
      grow_.leaves.blade(base, dir, across, length * (1 - 0.06 * k), path[0], 2.3, 0.5, true, 0);
    }
    return;
  }
  if (is_choke_) axis = V3{axis.x, -0.86, axis.z} + ray(angle, 0.45);
  if (p_.isCloseup() && is_choke_) axis = ray(angle, 1, -0.42);
  if (is_bare_) axis = ray(angle, 1, 0.4);
  const double size = is_ninebark_ ? 0.057 : is_elder_ ? 0.083 : is_choke_ ? 0.047 : is_bare_ ? 0.011 : 0.05;
  const V3 anchor = path.at(t), side = ray(angle + PI / 2);
  const double length = p_.height * size * (1 + 0.13 * j()), width = is_sumac_ ? 0.19 : 0.5;
  // Two crossed cards have depth also when they are seen from above.
  if (!p_.isCloseup())
    grow_.leaves.blade(anchor, axis.normalized(), side.cross(axis).normalized(), length, path[0], 1.22, width, true, 0);
  grow_.leaves.blade(anchor, axis.normalized(), side, length, path[0], 1.32, width, true, 0);
}

void Cane::dress(const Limb& path, double angle) {
  const Recipe& p = p_;
  if (!p.density) return;
  if (is_bare_) {
    for (int k = 0; k < 8; k++) head(path, 0.09 + k * 0.12 + 0.035 * j(), angle + k * turn);
    return;
  }
  // Whole compound leaves are longer than single blades.
  const double length_scale = (is_ninebark_ ? 0.49
                               : is_elder_  ? 1.37
                               : is_choke_  ? 0.47
                               : is_sumac_  ? 1.39
                                            : 0.4) /
                              0.4;
  const int count = std::max(2, int(rounded(p.density * (is_service_ || is_elder_ ? 5 : is_sumac_ ? 12 : 13))));
  for (int k = 0; k < count; k++) {
    // The end of a shoot stays bare below the upright fruit of a sumac.
    const double t = (is_sumac_ ? 0.64 : 0.12) + (is_sumac_   ? 0.2
                                                  : is_elder_ ? 0.49
                                                  : is_choke_ ? 0.64
                                                              : 0.84) *
                                                     k / count;
    const double theta = angle + (is_elder_ ? k * PI / 2 : k * turn) + 0.26 * j();
    for (int side = 0; side < (is_elder_ ? 2 : 1); side++) {
      const double az = theta + side * PI;
      const double lift = is_sumac_ ? -0.52 + 0.55 * k / count : is_ninebark_ ? 0.12 : 0.32;
      const V3 axis = ray(az, 1, lift + (is_ninebark_ ? 1.1 : 0.38) * j()).normalized();
      const double length = p.height * (p.leaf_size * length_scale) * 0.1 * (1 + 0.19 * j());
      grow_.leaves.blade(path.at(t), axis, ray(az + PI / 2), length, path[0], 1.19 + 0.16 * j());
    }
  }
  const bool is_display = p.isCloseup() && (is_choke_ || is_ninebark_);
  if (j() < (is_display ? 0.97 : is_sumac_ ? 0.77 : is_choke_ ? 0.62 : is_elder_ ? -0.08 : 0.71)) head(path, 1, angle);
}

void Cane::grow(const Limb& trunk, int i, double a) {
  const Recipe& p = p_;
  Wood& wood = grow_.wood;
  const double h = p.height, spread = std::sqrt((i + 0.5) / p.branches);
  // Ninebark opens into a fountain. Thickets with fruit stay more upright.
  const double reach = p.spread * spread * (0.79 + 0.12 * r()) * (is_ninebark_ ? 1.42 : is_choke_ ? 1.25 : 1);
  const double rise = 0.77 - (is_ninebark_ ? 0.42 : 0.24) * spread * spread + 0.09 * r();
  const double radius = p.radius * ((is_sumac_ ? 0.46 : is_elder_ ? 0.33 : 0.22) + 0.12 * r()) * (is_choke_ ? 0.8 : 1);
  // Each comes up by itself from a root that runs just below the ground.
  const double run = (is_sumac_ ? 0.17 : is_choke_ ? 0.104 : 0.04) * spread * h;
  const Limb root = wood.limb(trunk.at(0.12), ray(a, run, -0.009 * h), radius, 4, 5, 1, -0.06, 0.94);
  const Limb stem = wood.limb(root.at(1), ray(a, h * reach - run, h * rise), radius, 10, 8, 1,
                              is_ninebark_ ? 0.3
                              : is_elder_  ? 0.19
                                           : 0.055,
                              0.23);
  if (!is_sumac_ && !is_bare_) dress(stem, a);
  for (int k = 0; k < int(p.forks); k++) {
    const double t = (is_sumac_ ? 0.58 : 0.22) + (is_sumac_ ? 0.4 : 0.76) * (k + 0.5) / p.forks;
    const double angle = a + (k % 2 ? 1 : -1) * (1.02 + 0.75 * r());
    const Node start = stem.at(t);
    const double height = is_sumac_ ? h * (0.84 + 0.09 * r()) - start.y : h * (0.17 + 0.1 * r());
    const double length = h * (is_sumac_ ? 0.22 : 0.123) * (0.94 + 0.36 * r());
    const Limb fork =
        wood.limb(start, ray(angle, length, height), radius * (is_sumac_ ? 0.6 - 0.13 * t : 0.45 - 0.21 * t), 6, 6, 2,
                  is_elder_   ? 0.23
                  : is_sumac_ ? 0.32
                              : 0.08,
                  0.21);
    dress(fork, angle);
    const int shoots = is_sumac_ ? 3 : is_service_ ? 7 : is_elder_ ? 3 : is_bare_ ? 2 : 4;
    for (int m = 0; m < shoots; m++) {
      const double az = angle + turn * m + r();
      const Node base = fork.at(0.31 + 0.68 * (m + 0.5) / shoots);
      const V3 step = ray(az, h * (is_sumac_ ? 0.11 : 0.078), h * (0.071 + 0.049 * r()));
      dress(wood.limb(base, step, radius * (is_sumac_ ? 0.27 : 0.105), 4, 4, 3, is_sumac_ ? 0.32 : 0.045), az);
    }
  }
}

}  // namespace

void growCane(Grower& grow, const Limb& trunk, int i, double a) { Cane(grow).grow(trunk, i, a); }

}  // namespace treegen
