// How the foot of a branch maps onto the bark of the trunk. Only for the files that make up `Wood`.
#pragma once
#include <array>

#include "wood.hpp"

namespace treegen {

struct Wood::Junction {
  int ring;  // the first one of the branch that is clear of the trunk
  V3 direction, tangent, out, across;
  double centre, rise, radius, pitch, angle;
  int sides;
  double last_row;

  // The row and column of the trunk below a corner of the branch.
  std::array<double, 2> footprint(const V3& offset) const {
    const double vertical = offset.dot(tangent) - rise * offset.dot(out);
    const double bend = std::asin(clamp(1.47 * offset.dot(across) / radius, -0.96, 0.96));
    return {clamp(centre + (vertical * (vertical < 0 ? 1.68 : 1.38) - rise * radius * (1 - std::cos(bend))) / pitch, 0, last_row),
            (angle + bend) * sides / (2 * PI)};
  }
};

}  // namespace treegen
