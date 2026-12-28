// How leaves and flowers are spread around their stems.
#pragma once
#include "maths.hpp"

namespace treegen {

// The golden angle, from one leaf to the next.
inline const double turn = PI * (3 - std::sqrt(5.0));

// A level direction, as long as `length`.
inline V3 ray(double angle, double length = 1) { return {std::cos(angle) * length, 0, std::sin(angle) * length}; }

// A place next to another one, at a distance and a height.
inline V3 beside(const V3& place, double angle, double distance, double height) {
  return place + ray(angle) * distance + V3{0, height, 0};
}

}  // namespace treegen
