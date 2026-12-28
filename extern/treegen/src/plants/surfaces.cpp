#include "plants/surfaces.hpp"

namespace treegen {

using std::abs, std::cos, std::max, std::min, std::pow, std::sin, std::sqrt;

Frame::Frame(const V3& axis) {
  u_ = axis.cross(abs(axis.x) < 0.9 ? V3{1, 0, 0} : up).normalized();
  v_ = axis.cross(u_);
}

Surfaces::Surfaces(Sink& sink, const Recipe& recipe) : sink_(sink), recipe_(recipe) {
  // Two herbs keep a narrow opaque strip of their own leaf picture for stalks, see plants/native-leaves.js.
  const bool is_native_herb =
      recipe.isCloseup() && (recipe.species == "Common Milkweed" || recipe.species == "Wild Geranium");
  leaf_share_ = is_native_herb ? 0.025 : 1;
}

void Surfaces::vertex(const V3& position, int panel, double u, double v, const Colour& colour) {
  if (!panel) v *= leaf_share_;
  sink_.vertex(position * recipe_.height, up, 0.5 + 0.25 * (panel % 2 + 0.055 + 0.89 * u),
               0.5 + 0.25 * ((panel >> 1) + 0.055 + 0.89 * v), colour);
}

void Surfaces::tube(const V3& from, const V3& to, double radius, double tip, const Colour& colour, int sides) {
  const Frame around((to - from).normalized());
  for (int j = 0; j <= 1; j++)
    for (int i = 0; i <= sides; i++) {
      const V3 place = (j ? to : from) + around(i * 2 * PI / sides) * (j ? tip : radius);
      // Clear of the cross veins and in one tone, so that a stem of many short tubes does not turn into bamboo.
      vertex(place, 0, double(i) / sides, 0.03 * j, colour);
      if (j && i) stitch(sink_.count - 1, uint32_t(sides));
    }
}

void Surfaces::bead(const V3& centre, const V3& axis, double width, double height, const Colour& colour, int sides,
                    int rows, std::string_view fruit) {
  const Frame around(axis);
  const bool is_apple = fruit == "apple";
  const auto seam = [](double theta) { return pow(max(0.0, cos(theta)), 64); };
  for (int j = 0; j <= rows; j++) {
    const double a = PI * ((j + 0.016) / (rows + 0.032) - 0.5), z = sin(a);
    const V3 base = centre + axis * (z * height * (is_apple ? 1 - 0.19 * pow(z, 10) : 1));
    for (int i = 0; i <= sides; i++) {
      const double theta = 2 * PI * i / sides;
      double lobe = is_apple ? 1 - 0.089 * z + 0.026 * cos(5 * theta) * z * z : 1;
      if (fruit == "gooseberry") lobe = 1 + 0.049 * cos(6 * theta) * (1 - z * z);
      if (fruit == "ribbed") lobe = 1 + 0.14 * cos(8 * theta) - 0.11 * z * z;
      if (fruit == "cone") lobe = 1 - 0.29 * z + 0.061 * cos(theta * 6 + 14 * a);
      if (fruit == "persimmon") lobe = 1 + 0.042 * cos(4 * theta) - 0.09 * z;
      if (fruit == "pear") lobe = 1 + 0.36 * z - 0.109 * cos(z * 4);
      if (fruit == "pear" || fruit == "avocado") lobe *= 1 + 0.19 * z;
      if (fruit == "lemon") lobe = 1 - 0.115 * z * z + 0.032 * cos(9 * theta);
      if (fruit == "peach" || fruit == "apricot") lobe = 1 - 0.126 * seam(theta);
      const bool is_scale = fruit == "scaled" && i % sides % 2 == j % 2;
      if (fruit == "scaled") lobe = (1 - 0.1 * z) * (is_scale ? 1.07 : 0.93);
      if (fruit == "almond") lobe = 0.87 + 0.1 * cos(2 * theta) - 0.16 * z * z;
      Colour shade = colour * (0.74 + 0.4 * j / rows);
      if (is_apple)
        shade = shade.lerp(Colour("#f3ae46"), 0.16 * (1 - z) * (0.5 + 0.5 * cos(theta * 3 + sin(theta * 17))));
      // A red cheek fades into the yellow side, with a dark line in the suture.
      if (fruit == "peach") {
        shade = shade.lerp(Colour("#f0b443"), 0.72 * (0.5 - 0.5 * cos(theta + 0.9)));
        shade = shade.lerp(Colour("#a92820"), 0.62 * max(0.0, cos(theta + 0.9 + 0.5 * z)) + 0.35 * seam(theta));
      }
      if (fruit == "scaled" && !is_scale) shade = shade.lerp(Colour("#4a3a20"), 0.62);
      vertex(base + around(theta) * (width * cos(a) * lobe), 3, double(i) / sides, double(j) / rows, shade);
      if (!i || !j) continue;
      const uint32_t corner = sink_.count - 1, width_below = uint32_t(sides);
      if (is_scale) sink_.quad(corner - 1, corner - width_below - 2, corner - width_below - 1, corner);
      else stitch(corner, width_below);
    }
  }
}

void Surfaces::blade(const V3& base, const V3& axis, const V3& direction, double length, double width, double rise,
                     double arch, const Colour& colour, const BladeStyle& style) {
  const auto& [panel, notch, teeth, serration, shape, fold, flare, ripple, rows, cols, phase, torsion, tip_colour,
               margin] = style;
  const std::string& species = recipe_.species;
  const V3 across = direction.cross(axis).normalized();
  for (int j = 0; j <= rows; j++) {
    const double t = double(j) / rows;
    const double edge =
        serration ? 1 - serration * (j % 2) : teeth ? 1 - 0.16 * (1 - std::fmod(teeth * t, 1)) : 1;
    const double half = width * (0.022 + pow(max(0.0, sin(PI * t)), shape) * (1 + flare * (t - 0.5))) * edge;
    const V3 middle = base + direction * (length * t) + axis * (rise * t + arch * 4 * t * (1 - t));
    for (int i = 0; i <= cols; i++) {
      double x = double(i) / cols * 2 - 1;
      // The inner columns move out, so that a pale margin stays a narrow rim.
      if (margin && abs(x) == 0.5) x *= 1.36;
      const double lift = fold * x * x + ripple * (sin(12 * t + phase + 6 * x) + 0.41 * sin(27 * t + 13 * x)) * t;
      const double twist = torsion * t * t;
      V3 place = middle + across * (x * half * cos(twist)) + axis * (half * (lift + x * sin(twist)));
      const bool is_petal = panel == 1;
      if (is_petal && species == "Chinese Pink" && i % 2) place += direction * (-length * 0.112 * pow(t, 6));
      if (notch) place += direction * (-length * notch * pow(t, 6) * (1 - x * x));
      const double light = (0.65 + 0.48 * sqrt(t)) * (1 - 0.11 * abs(x) + 0.045 * sin(x * 12 + phase + t * 6));
      Colour shade = colour * light;
      if (margin && abs(x) > 0.9) shade = shade.lerp(*margin, 0.92);
      if (tip_colour) shade = shade.lerp(*tip_colour, min(1.0, pow(t, 1.4) * 1.3));
      if (is_petal) {
        if (species == "Chinese Pink" && t > 0.19 && t < 0.39 + 0.038 * cos(x * 12)) shade *= 0.32;
        if (species == "Silk Floss Tree") {
          shade = shade.lerp(Colour("#ffeab0"), max(0.0, 1 - 1.76 * t));
          if (t < 0.45 && sin(57 * x + cos(19 * t)) > 0.75 && cos(48 * t + phase) > 0.35) shade *= 0.29;
        }
        if (notch && t > 0.86 && abs(x) < 0.45) shade *= 0.46;
        if (species == "Blanketflower" && t < 0.68 + 0.045 * sin(6 * x))
          shade = {light * 0.63, light * 0.026, light * 0.008};
        if (species == "Flannel Flower" && t > 0.864) shade *= Colour("#afbc77");
        if (species == "Tidy Tips" && t > 0.71 + 0.043 * cos(5 * x)) shade = {light, light, light * 0.94};
        if (species == "Royal Bluebell") shade = shade.lerp(Colour("#d3d6ff"), 0.83 * pow(1 - t, 3));
      }
      vertex(place, panel, double(i) / cols, t, shade);
      if (j && i) stitch(sink_.count - 1, uint32_t(cols));
    }
  }
}

void Surfaces::strip(std::span<const V3> points, std::span<const double> widths, const V3& across,
                     const Colour& colour) {
  for (size_t j = 0; j < points.size(); j++) {
    const double t = double(j) / double(points.size() - 1);
    for (int i = 0; i <= 1; i++) {
      vertex(points[j] + across * ((2 * i - 1) * widths[j]), 3, i, t, colour * (0.94 + 0.12 * t));
      if (j && i) stitch(sink_.count - 1, 1);
    }
  }
}

void Surfaces::compassLeaf(const V3& base, const V3& direction, double length, double width, double inclination,
                           const Colour& colour) {
  const V3 across = direction.cross(up).normalized();
  const V3 spine = direction * sin(inclination) + up * cos(inclination);
  const V3 normal = across.cross(spine).normalized();
  constexpr double profile[] = {.04, .07, .12, .58, .69, .15, .88, .97, .17, 1,   .94,
                                .15, .86, .76, .13, .61, .49, .12, .32, .24, .01};
  constexpr int last = int(std::size(profile)) - 1;
  for (int j = 0; j <= last; j++) {
    const double t = double(j) / last;
    for (int i = 0; i <= 4; i++) {
      const double x = i / 2.0 - 1, y = width * profile[j] * x;
      const V3 place = base + spine * (length * t + .31 * abs(y)) + across * y +
                       normal * (.17 * abs(y) + .04 * length * sin(PI * t));
      vertex(place, 0, i / 4.0, t, colour * (i == 2 ? 1.19 : .88 + .18 * t));
      if (i && j) stitch(sink_.count - 1, 4);
    }
  }
}

void Surfaces::fanLeaf(const V3& origin, const V3& forward, const Colour& colour) {
  constexpr int steps = 64;
  const V3 side = forward.cross(up);
  for (int j = 0; j <= 8; j++) {
    const double t = j / 8.0;
    for (int i = 0; i <= steps; i++) {
      const double u = 2.0 * i / steps - 1, a = u * 2.94;
      const double r = t * (.051 + .019 * cos(a)) * (1 - .92 * pow(abs(u), 12));
      V3 place = origin + side * (r * sin(a) * 1.04) + forward * (r * cos(a));
      place.y += r * (.38 - .72 * t + .06 * cos(6 * a));
      // The shape holds the notch. The picture only gives its solid middle.
      vertex(place, 0, .5 + .4 * t * sin(a), .5 + .4 * t * cos(a), colour * (.98 + .08 * cos(6 * a)));
      if (i && j) stitch(sink_.count - 1, steps);
    }
  }
}

}  // namespace treegen
