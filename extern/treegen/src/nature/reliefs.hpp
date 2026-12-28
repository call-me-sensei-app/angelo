// Patterns that pictures show and shapes sometimes follow: the channels of brain corals, the pits of morels, clipped
// leaves and woolly rosettes. Ported from nature/coral-pattern.js, turned.js, clipped.js and new-zealand-alpine.js.
//
//   coralChannels(seed, count)       CoralChannels(seed, count)(u, t)
//   morelPits(seed)                  MorelPits(seed)(u, t)
//   leafCarpet(seed, count, width)   LeafCarpet(seed, count, width)(u, t), [light, height] is a Relief
//   woolRosettes(seed)               WoolRosettes(seed)(u, t), the same
#pragma once
#include "maths.hpp"

namespace treegen {

// Quarter circles that join: each cell holds two of them, turned one way or the other.
class CoralChannels {
 public:
  CoralChannels(double seed, int count) : columns_(count * 2), count_(count), phase_(seed * 0.013) {
    for (int i = 0; i < columns_ * count; i++) maze_.push_back(std::sin(i * 124.71 + seed) > 0);
  }
  // How high the ridge is there, from 0 to 1.
  double operator()(double u, double t) const {
    const double a = u * PI * 2 + phase_;
    const double x = u * columns_ + 0.17 * std::cos(29 * t + std::sin(6 * a));
    const double y = t * (count_ - 1) + 0.23 * std::cos(5 * a + std::sin(t * 16)) + 0.37;
    const double fx = std::floor(x), fy = std::floor(y);
    const double at = fy * columns_ + std::fmod(fx + columns_, columns_);
    const bool flip = at >= 0 && at < double(maze_.size()) && maze_[size_t(at)];
    const double dx = x - fx, dy = flip ? y - fy : 1 - y + fy;
    const double distance = std::min(std::hypot(dx, dy), std::hypot(1 - dx, 1 - dy));
    const double ridge = 0.5 + 0.5 * std::cos((distance - 0.5) * PI * 2.5);
    const double groove = 1 - 0.56 * std::max(0.0, 1 - std::abs(distance - 0.5) * 13);
    return ridge * groove * clamp(7 * t);
  }

 private:
  int columns_, count_;
  double phase_;
  std::vector<bool> maze_;
};

// Honeycomb pits of a morel.
class MorelPits {
 public:
  explicit MorelPits(double seed) : seed_(seed) {}
  double operator()(double u, double t) const;

 private:
  double jitter(double i, double j, int k) const;
  double seed_;
};

struct Relief {
  double light, height;
};

// Overlapping leaves on a clipped surface, seen from outside: the topmost leaf, or the dark gap between them.
class LeafCarpet {
 public:
  LeafCarpet(double seed, int count, double width) : seed_(seed), width_(width), count_(count) {}
  Relief operator()(double u, double t) const;

 private:
  double seed_, width_;
  int count_;
};

// Close packed rosettes, about five millimetres wide: soft woolly tufts with a slightly darker heart.
class WoolRosettes {
 public:
  explicit WoolRosettes(double seed);
  Relief operator()(double u, double t) const;

 private:
  static constexpr int count = 30, across = count + 2;
  std::vector<float> places_;
};

}  // namespace treegen
