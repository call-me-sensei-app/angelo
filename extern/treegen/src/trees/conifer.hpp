// The shoots of conifers, with every needle. The same shoots are drawn into the picture of a tree and modelled for
// those that are seen from close by. Ported from conifer.js, pine.js, spruce.js and branchlet.js.
#pragma once
#include <vector>

#include "../plants/surfaces.hpp"
#include "leaves.hpp"

namespace treegen {

// Grows along y from the origin, and is drawn as seen along z. Lengths are metres.
struct ConiferShoot {
  struct Stem {
    V3 a, b;
    double radius;
    bool is_green = false;  // instead of wood
  };
  struct Bud {
    V3 base, direction;
    double radius;
  };
  struct Needle {
    V3 a{}, b{}, joint{};
    double light = 1;
    double radius = 0;  // 0 is the usual one of pines and spruces
  };
  std::vector<Stem> stems;
  std::vector<Bud> buds;
  std::vector<Needle> needles;
  bool has_joints = false;  // needles bend halfway
  bool is_flat = false;     // blades instead of needles
  double length = 0, span = 0;  // how far it reaches along y, and along x to both sides
  // The length of a shoot in the tree as a share of `length`.
  double needle_scale = 1;

  // What it costs to model.
  uint32_t triangles() const {
    return uint32_t(8 * stems.size() + 24 * buds.size() + (has_joints ? 12 : 4) * needles.size());
  }
  // Holds dense shoots within what can be modelled. Keeps `count` groups of `size` needles, taken evenly from the
  // whole shoot up to its tip.
  void thin(size_t count, size_t size = 1);
};

// There is a different one for each `tile`, a quarter of the picture.
ConiferShoot coniferShoot(const Recipe& recipe, const LeafProfile& profile, int tile);

// The kinds, for profiles with `pine`, `spruce` and `branchlet`.
ConiferShoot pineShoot(const Recipe& recipe, const LeafProfile& profile, int tile);
ConiferShoot spruceShoot(const Recipe& recipe, const LeafProfile& profile, int tile);
ConiferShoot branchletShoot(const Recipe& recipe, const LeafProfile& profile, int tile);
ConiferShoot cordShoot(const Recipe& recipe, const LeafProfile& profile, int tile);  // for those with a plan of cords

// The card of a shoot in the crown. The three directions have length one and are square to each other.
struct ShootCard {
  V3 base, direction, side, axis;
  double length;
  Colour green;
};

// Models a shoot in the place of its card, into the sink of the brush.
void meshConifer(Surfaces& brush, const ConiferShoot& shoot, const ShootCard& card);

}  // namespace treegen
