#include "nature/reliefs.hpp"

namespace treegen {

using std::abs, std::cos, std::floor, std::fmod, std::max, std::min, std::sin;

// A number from 0 to 1 that only depends on x.
static double scramble(double x) {
  const double s = sin(x) * 43758.5453;
  return s - floor(s);
}

double MorelPits::jitter(double i, double j, int k) const {
  return scramble((fmod(i + 9, 9) * 12.9898 + j * 78.233 + k * 37.719 + seed_) * 1.7);
}

double MorelPits::operator()(double u, double t) const {
  const double x = u * 9, y = t * 9, ix = floor(x), iy = floor(y);
  double near = 9, next = 9;
  for (double j = iy - 1; j <= iy + 1; j++)
    for (double i = ix - 1; i <= ix + 1; i++) {
      const double dx = i + 0.5 + (fmod(j, 2) != 0 ? 0.25 : -0.25) + 0.5 * (jitter(i, j, 1) - 0.5) - x;
      const double dy = j + 0.5 + 0.5 * (jitter(i, j, 2) - 0.5) - y, d = std::hypot(dx, dy * 0.8);
      if (d < near) {
        next = near;
        near = d;
      } else if (d < next) {
        next = d;
      }
    }
  return clamp((next - near) * 1.7);
}

Relief LeafCarpet::operator()(double u, double t) const {
  const auto hash = [](double a, double b, double c) { return scramble(a * 127.1 + b * 311.7 + c * 74.7); };
  const double x = u * count_, y = t * count_, ix = floor(x), iy = floor(y);
  double best = -1;
  Relief top{0.42, 0.2};
  for (double j = iy - 1; j <= iy + 1; j++)
    for (double i = ix - 1; i <= ix + 1; i++)
      for (int k = 0; k < 2; k++) {
        const double a = fmod(i + count_, count_), b = fmod(j + count_, count_), order = hash(a, b, k * 3 + seed_);
        if (order < best) continue;
        const double spin = hash(a, b, k * 5 + 1 + seed_) * 2 * PI;
        const double dx = x - i - hash(a, b, k * 7 + 2 + seed_), dy = y - j - hash(a, b, k * 11 + 4 + seed_);
        const double along = dx * cos(spin) + dy * sin(spin), across = dy * cos(spin) - dx * sin(spin);
        const double d = std::hypot(along / 0.78, across / (0.78 * width_));
        if (d > 1) continue;
        best = order;
        const double vein = 1 - min(1.0, abs(across) / (0.1 * width_ + 0.02));
        top.light = 0.62 + 0.36 * order + 0.1 * (across > 0 ? 1 : -1) + 0.08 * vein - 0.2 * std::pow(d, 6);
        top.height = 0.3 + 0.5 * order + 0.1 * (1 - d) - 0.05 * vein;
      }
  return top;
}

WoolRosettes::WoolRosettes(double seed) : places_(size_t(across * across * 2)) {
  const auto hash = [=](int x, int y, int k) { return scramble(x * 127.1 + y * 311.7 + k * 74.7 + seed); };
  for (int y = 0; y < across; y++)
    for (int x = 0; x < across; x++) {
      const auto k = size_t(2 * (y * across + x));
      places_[k] = float(x + 0.5 * (y % 2) + 0.5 * (hash(x, y, 1) - 0.5));
      places_[k + 1] = float(y + 0.5 + 0.5 * (hash(x, y, 2) - 0.5));
    }
}

Relief WoolRosettes::operator()(double u, double t) const {
  const double x = u * count + 1, y = t * count + 1;
  const int column = int(floor(x)), row = int(floor(y));
  double near = 9, next = 9;
  for (int j = max(0, row - 2); j <= min(count + 1, row + 2); j++)
    for (int i = max(0, column - 2); i <= min(count + 1, column + 2); i++) {
      const auto k = size_t(2 * (j * across + i));
      const double d = std::sqrt(square(places_[k] - x) + square(places_[k + 1] - y));
      if (d < near) {
        next = near;
        near = d;
      } else if (d < next) {
        next = d;
      }
    }
  const double seam = min(1.0, (next - near) * 2.2), pit = max(0.0, 1 - near * 3.6);
  return {0.85 + 0.11 * seam - 0.09 * pit, 0.4 + 0.17 * seam - 0.07 * pit};
}

}  // namespace treegen
