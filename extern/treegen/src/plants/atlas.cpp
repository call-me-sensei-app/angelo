#include "plants/atlas.hpp"

#include <limits>
#include <stdexcept>

namespace treegen {

using std::abs, std::cos, std::exp, std::max, std::min, std::pow, std::sin;

constexpr uint32_t window = 256;  // corners that are remembered

ProjectedAtlas::ProjectedAtlas(Canvas& canvas, const Recipe& recipe, double spread, int views, const Cloth* cloth,
                               double height_scale)
    : canvas_(canvas),
      recipe_(recipe),
      cloth_(cloth),
      depth_(size_t(canvas.n) * canvas.n, -std::numeric_limits<float>::infinity()),
      cell_(canvas.n / 2.0),
      scale_((cell_ - 4) * 0.49 / spread),
      height_((cell_ - 4) * 0.95 * height_scale) {
  for (int i = 0; i < views; i++) {
    // A fourth side takes the place of the surfaces where none are needed.
    const double angle = i == 3 ? PI / 2 : i * PI / 3;
    views_.push_back({i % 2 * canvas.n / 2, (i >> 1) * canvas.n / 2, cos(angle), sin(angle), std::vector<Corner>(window)});
  }
}

void ProjectedAtlas::vertex(const V3& p, const V3&, double u, double v, const Colour& linear) {
  const Colour colour = linear.toSrgb();
  for (View& view : views_) {
    Corner& corner = view.corners[count % window];
    corner.x = float(cell_ * 0.5 + scale_ * (p.x * view.c + p.z * view.s));
    corner.y = float(2 + height_ * p.y);
    corner.z = float(p.z * view.c - p.x * view.s);
    corner.r = float(colour.r * 255);
    corner.g = float(colour.g * 255);
    corner.b = float(colour.b * 255);
    if (cloth_) {
      corner.u = float(cloth_->origin + (u - 0.5) * cloth_->scale);
      corner.v = float(cloth_->origin + (v - 0.5) * cloth_->scale);
    }
  }
  count++;
}

void ProjectedAtlas::quad(uint32_t a, uint32_t b, uint32_t c, uint32_t d) {
  if (d - a >= window) throw std::out_of_range("A surface has too many corners in a row");
  for (const View& view : views_) {
    triangle(view, a, b, c);
    triangle(view, a, c, d);
  }
}

void ProjectedAtlas::tri(uint32_t a, uint32_t b, uint32_t c) {
  for (const View& view : views_) triangle(view, a, b, c);
}

void ProjectedAtlas::triangle(const View& view, uint32_t i0, uint32_t i1, uint32_t i2) {
  const Corner &a = view.corners[i0 % window], &b = view.corners[i1 % window], &c = view.corners[i2 % window];
  const double ax = a.x, ay = a.y, ux = b.x - ax, uy = b.y - ay, vx = c.x - ax, vy = c.y - ay;
  const double det = ux * vy - uy * vx;
  if (abs(det) < 1e-7) return;
  const auto first = [](float p, float q, float r) { return int(max(1.0, std::floor(double(min({p, q, r}))))); };
  const auto last = [&](float p, float q, float r) { return int(min(cell_ - 2, std::floor(double(max({p, q, r}))))); };
  const int x0 = first(a.x, b.x, c.x), x1 = last(a.x, b.x, c.x), y0 = first(a.y, b.y, c.y), y1 = last(a.y, b.y, c.y);
  const double dz = double(b.z) - a.z, ez = double(c.z) - a.z;
  const double nx = (uy * ez - vy * dz) * scale_, ny = (vx * dz - ux * ez) * height_;
  const double light = 0.81 + 0.21 * abs(det + 0.32 * ny - 0.47 * nx) / std::sqrt(nx * nx + ny * ny + det * det);
  const int n = canvas_.n;
  for (int j = y0; j <= y1; j++)
    for (int i = x0; i <= x1; i++) {
      const double dx = i + 0.5 - ax, dy = j + 0.5 - ay;
      const double s = (dx * vy - dy * vx) / det, t = (dy * ux - dx * uy) / det, w = 1 - s - t;
      if (s < 0 || t < 0 || w < 0) continue;
      const double z = a.z + dz * s + ez * t;
      const size_t pixel = size_t(view.y + j) * size_t(n) + size_t(view.x + i), k = pixel * 4;
      if (depth_[pixel] >= z) continue;
      depth_[pixel] = float(z);
      const auto between = [&](float Corner::*part) { return w * (a.*part) + s * (b.*part) + t * (c.*part); };
      canvas_.albedo[k] = toByte(light * between(&Corner::r));
      canvas_.albedo[k + 1] = toByte(light * between(&Corner::g));
      canvas_.albedo[k + 2] = toByte(light * between(&Corner::b));
      canvas_.albedo[k + 3] = 255;
      canvas_.orm[k] = toByte(196 + 56 * j / cell_);
      canvas_.orm[k + 1] = toByte(255 * (0.33 + 0.51 * recipe_.roughness));
      canvas_.orm[k + 3] = 255;
      canvas_.height[pixel] = float(0.026 + 0.02 * z);
      if (!cloth_) continue;
      const size_t texel =
          4 * (size_t(std::floor(between(&Corner::v))) * size_t(cloth_->stride) + size_t(std::floor(between(&Corner::u))));
      for (size_t m = 0; m < 3; m++) canvas_.albedo[k + m] = toByte(canvas_.albedo[k + m] * (cloth_->albedo[texel + m] / 255.0));
      canvas_.orm[k + 1] = cloth_->orm[texel + 1];
    }
}

void paintFlowerSurface(Canvas& canvas, const Recipe& p, std::string_view form, bool is_grass) {
  const int n = canvas.n, size = n / 4;
  const bool is_straight = form == "iris" || form == "bract" || form == "torch" || form == "bells" || is_grass;
  for (int panel = 0; panel < 4; panel++)
    for (int j = 0; j < size; j++)
      for (int i = 0; i < size; i++) {
        const int x = n / 2 + panel % 2 * size + i, y = n / 2 + (panel >> 1) * size + j;
        const size_t k = size_t(y) * size_t(n) + size_t(x);
        const double u = ((i + 0.5) / size - 0.5) * 2.2, v = (j + 0.5) / size;
        const double grain = sin(i * 259.3 + j * 126.1 + p.seed) * sin(66.0 * i - 97.0 * j);
        const double rib = exp(-abs(u) * 33);
        const double veins = cos((u + 0.028 * sin(10 * v + u * 5)) * 44 + sin(u * 31));
        double shade = 0.91 + 0.041 * veins + 0.041 * grain + 0.032 * sin(12 * v + u * 6);
        double depth = 0.01 * veins + 0.01 * grain, mark = 0;
        if (panel == 0) {
          const double side = pow(sin((is_straight ? u * 8 : v * 11 - abs(u) * 3) * PI), 10);
          shade = 0.83 + 0.14 * rib + 0.11 * side + 0.05 * grain + 0.04 * veins;
          depth = 0.13 * rib + 0.038 * side + 0.008 * grain;
          if (is_grass) {
            const double fibre = sin(103 * u + 0.7 * sin(29 * u + p.seed) + 0.31 * sin(v * 12));
            const double rim = min(1.0, pow(abs(u), 12));
            shade *= (0.7 + 0.36 * std::sqrt(v)) * (1 + 0.066 * fibre + 0.12 * rim);
            depth += 0.014 * fibre - 0.045 * rim;
          }
          if (form == "trout" && sin(u * 9 + v * 7) * cos(v * 23 + sin(u * 13)) > 0.38) shade *= 0.65;
        } else if (panel == 2) {
          if (p.species == "Common Poppy") mark = 0.94 * exp(-(square(v - 0.21) * 81 + u * u * 3.7));
          if (form == "iris") {
            const double line = abs(v - 0.32 - 0.18 * u * u - 0.015 * cos(u * 34));
            mark = min(0.94, 0.62 * exp(-line * 71) + 0.85 * exp(-line * 8) * pow(max(0.0, veins), 3));
          } else if (form == "lily") {
            const double streak = pow(sin(u * 19 + 1.3 * sin(6 * v + u * 2)), 12);
            mark = v > 0.11 && v < 0.74 && sin(v * 27 + cos(u * 18) * 6) > 0.05 ? 0.95 * streak : 0;
          } else if (form == "fiveSpot") {
            mark = clamp((1 - std::hypot(u * 2.55, (v - 0.51) * 7.3)) * 13);
          } else if (form == "trout") {
            mark = 0.82 * exp(-abs(v - 0.21 - 0.09 * abs(u)) * 43);
          } else if (form == "eye") {
            mark = v < 0.42 + 0.04 * cos(u * 4) ? 0.95 : 0;
            if (abs(u) < 0.3 && v > 0.29 && v < 0.4) mark = 0;
          }
        } else if (panel == 3) {
          const double bump = form == "apple" || form == "citrus"
                                  ? 0.35 + 0.48 * grain + 0.16 * sin(17 * u + sin(29 * u) + v * 3)
                                  : square(sin(u * 32)) * square(cos(v * 82));
          shade = 0.85 + 0.14 * bump + 0.055 * grain;
          depth = 0.076 * bump;
        }
        canvas.albedo[4 * k] = toByte(255 * shade * (1 - 0.83 * mark));
        canvas.albedo[4 * k + 1] = toByte(255 * shade * (1 - 0.98 * mark));
        canvas.albedo[4 * k + 2] = toByte(255 * shade * (1 - 0.94 * mark));
        canvas.albedo[4 * k + 3] = 255;
        canvas.height[k] = float(depth);
        canvas.orm[4 * k] = 245;
        canvas.orm[4 * k + 1] = toByte(255 * (p.leaf_roughness.value_or(0.25 + 0.55 * p.roughness) + 0.06 * grain));
        canvas.orm[4 * k + 3] = 255;
      }
}

}  // namespace treegen
