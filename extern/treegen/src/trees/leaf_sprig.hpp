// Cards that carry a whole compound leaf, a tuft or a leafy twig. The same layout paints the picture and builds the
// curved blades that are seen from close by, so both show leaves of the true size. Ported from forest-leaves.js.
#pragma once
#include <vector>

#include "leaves.hpp"

namespace treegen {

// One blade. Lengths are shares of the card, and angles are measured from its long axis.
struct SprigLeaf {
  double y, angle, length, half, roll;

  // How far its middle bends aside at `t`, from its foot to its tip. `index` counts the blades of the card.
  double bend(int index, double t) const;
};

// In the order in which they are painted. There are two different cards.
std::vector<SprigLeaf> sprigLeaves(const Sprig& sprig, int tile);
// The width of a blade at `t`, as a share of its widest place.
double sprigWidth(const Sprig& sprig, double t);

}  // namespace treegen
