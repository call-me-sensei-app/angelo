#include "plants/paint.hpp"

#include <charconv>

namespace treegen {

using std::max, std::min, std::sin, std::sqrt;

Colour bytesOf(std::string_view hex) {
  uint32_t bits = 0;
  std::from_chars(hex.data() + 1, hex.data() + hex.size(), bits, 16);
  return {double(bits >> 16 & 255), double(bits >> 8 & 255), double(bits & 255)};
}

Painter::Painter(Canvas& canvas, int quarter, double roughness)
    : canvas_(canvas),
      x0_(size_t(quarter % 2 * canvas.n / 2)),
      y0_(size_t(quarter / 2 * canvas.n / 2)),
      cell_(canvas.n / 2.0),
      roughness_(roughness) {}

void Painter::stroke(double x, double y, double u, double v, double r, double s, const Colour& colour,
                     const Colour& tip) {
  x *= cell_;
  y *= cell_;
  u *= cell_;
  v *= cell_;
  r *= cell_;
  s *= cell_;
  const double dx = u - x, dy = v - y, margin = max(r, s) + 1, edge = cell_ - 2;
  const double length = dx || dy ? dx * dx + dy * dy : 1;  // squared
  const int x_first = int(max(1.0, std::floor(min(x, u) - margin))),
            x_last = int(min(edge, std::ceil(max(x, u) + margin)));
  const int y_first = int(max(1.0, std::floor(min(y, v) - margin))),
            y_last = int(min(edge, std::ceil(max(y, v) + margin)));
  const double gloss = 0.38 + 0.5 * roughness_;
  for (int j = y_first; j <= y_last; j++)
    for (int i = x_first; i <= x_last; i++) {
      const double a = i + 0.5 - x, b = j + 0.5 - y, t = clamp((a * dx + b * dy) / length);
      const double width = max(0.48, r + (s - r) * t);
      const double far = square(a - dx * t) + square(b - dy * t);
      if (far >= square(width + 0.5)) continue;
      const double distance = sqrt(far), alpha = min(1.0, width + 0.5 - distance);
      const size_t pixel = (y0_ + size_t(j)) * size_t(canvas_.n) + x0_ + size_t(i);
      uint8_t *albedo = &canvas_.albedo[4 * pixel], *orm = &canvas_.orm[4 * pixel];
      const double ridge = clamp(1 - distance / width);
      const double light = 0.85 + 0.19 * ridge + 0.07 * t + 0.043 * sin(75.0 * i + 123.0 * j);
      const double total = alpha + (1 - alpha) * albedo[3] / 255;
      for (int c = 0; c < 3; c++) {
        const double value = light * mix(colour[c], tip[c], t);
        albedo[c] = toByte(albedo[c] + (value - albedo[c]) * alpha / total);
      }
      albedo[3] = toByte(255 * total);
      canvas_.height[pixel] = float(0.013 + 0.029 * ridge);
      orm[0] = toByte(196 + 57 * j / cell_);
      orm[1] = toByte(255 * (gloss - 0.12 * ridge));
      orm[3] = 255;
    }
}

void Painter::blade(double x, double y, double dx, double dy, double bow, double width, const Colour& colour) {
  double a = x, b = y, w = 0.001;
  for (int k = 1; k <= 7; k++) {
    const double t = k / 7.0;
    const double u = x + t * dx, v = y + t * dy + 4 * t * (1 - t) * bow;
    // The sine at the very tip is a tiny number above zero.
    const double next = width * std::pow(sin(PI * t), 0.7);
    stroke(a, b, u, v, w, next, colour * (0.71 + 0.33 * t), colour);
    a = u;
    b = v;
    w = next;
  }
}

void padCutouts(Canvas& canvas, bool fine_stems) {
  const size_t n = size_t(canvas.n), cell = n / 2, row = 4 * n;
  auto &albedo = canvas.albedo, &orm = canvas.orm;
  const bool widens = fine_stems && n <= 128;
  std::vector<size_t> fringe;
  for (size_t y = 0, i = 0; y < n; y++)
    for (size_t x = 0; x < n; x++, i += 4) {
      if (albedo[i + 3]) continue;
      const size_t u = x % cell, v = y % cell;
      // Colours must not cross from one quarter into another.
      size_t source;
      if (u && albedo[i - 1]) source = i - 4;
      else if (u < cell - 1 && albedo[i + 7]) source = i + 4;
      else if (v && albedo[i - row + 3]) source = i - row;
      else if (v < cell - 1 && albedo[i + row + 3]) source = i + row;
      else continue;
      if (widens && u && v && u < cell - 1 && v < cell - 1) fringe.push_back(i);
      for (size_t c = 0; c < 3; c++) {
        albedo[i + c] = albedo[source + c];
        orm[i + c] = orm[source + c];
      }
    }
  for (const size_t i : fringe) albedo[i + 3] = orm[i + 3] = 160;
}

}  // namespace treegen
