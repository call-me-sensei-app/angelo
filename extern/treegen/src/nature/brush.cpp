#include "nature/brush.hpp"

#include "plants/surfaces.hpp"

namespace treegen {

using std::abs, std::cos, std::max, std::pow, std::sin, std::sqrt;

Brush::Brush(const Recipe& recipe, const Row& nature)
    : p(recipe), m(nature), form(nature.text("form")), count(int(nature.number("count"))),
      width(nature.number("width")), rng(recipe.seed), close(recipe.isCloseup()), base(recipe.leaf),
      accent(recipe.tips), phase(rng() * tau) {}

// The frame is carried along, so that stems with elbows do not turn over where they are upright.
void Brush::sweep(const Path& path, const Radius& radius, const Colour& colour, const SweepStyle& style) {
  V3 centre, axis, side, other;
  double r = 0, row = -1;
  patch(style.rows.value_or(6), style.cols.value_or(close ? 10 : 7), style.tile, [&](double u, double t) -> Dot {
    if (t != row) {
      centre = path(t);
      // One after the other: some paths draw random numbers.
      const V3 ahead = path(std::min(1.0, t + 0.001)), behind = path(max(0.0, t - 0.001));
      axis = (ahead - behind).normalized();
      if (axis.lengthSq() < 0.1) axis = upward;
      if (row < 0 || abs(axis.dot(side)) > 0.998) side = Frame(axis)(0);
      else side = (side + axis * -axis.dot(side)).normalized();
      other = axis.cross(side);
      r = radius(t);
      row = t;
    }
    const double a = u * tau;
    const V3 place = centre + side * (cos(a) * r) + other * (sin(a) * r);
    const V3 point = style.sculpt ? style.sculpt(place, centre, t, a) : place;
    return {point, style.paint ? style.paint(t, a, colour, point) : colour * (0.78 + 0.26 * t)};
  }, true);
}

void Brush::stem(const V3& from, const V3& to, double radius, double tip, const Colour& colour, SweepStyle style) {
  style.rows = style.rows.value_or(1);
  style.cols = style.cols.value_or(close ? 7 : 5);
  sweep([&](double t) { return from.lerp(to, t); }, [&](double t) { return radius + (tip - radius) * t; }, colour,
        style);
}

void Brush::bead(const V3& at, double w, double h, const Colour& colour, const BeadStyle& style) {
  const Frame ring(style.axis);
  const V3 side = ring(style.angle), other = ring(style.angle + PI / 2);
  const int rows = style.rows.value_or(close ? 7 : 5), cols = style.cols.value_or(close ? 11 : 8);
  patch(rows, cols, style.tile, [&](double u, double t) -> Dot {
    const double a = u * tau, latitude = PI * (t - 0.5), z = sin(latitude);
    const double r = w * max(0.004, cos(latitude)) * (style.shape ? style.shape(z, a) : 1);
    const V3 place = at + style.axis * (h * z) + side * (cos(a) * r) + other * (sin(a) * r * style.depth);
    return {place, style.paint ? style.paint(t, a, colour, place) : colour * (0.79 + 0.31 * t)};
  }, true);
}

// The midvein does not depend on the width. A blade with an arch rises first and then hangs down.
V3 Brush::blade(const V3& at, const V3& d, double length, double rise, double w, const Colour& colour,
                const LeafStyle& style) {
  const double arch = style.arch.value_or(0.1 * length);
  const V3 side = d.cross(style.axis).normalized(), n = side.cross(d).normalized();
  const Colour tint = varied(colour, 0.2);
  const Path path = style.mid ? style.mid : Path([&](double t) {
    return at + d * (length * t) + style.axis * (rise * t + arch * 4 * t * (1 - t)) + side * (style.curve * t * t);
  });
  const bool is_broad = w >= 0.044 && !style.is_fine;
  const int rows = style.rows.value_or(is_broad ? (close ? 16 : 10) : close ? 12 : 7);
  const int cols = style.cols.value_or(is_broad ? (close ? 8 : 6) : close ? 6 : 4);
  const double midrib = style.tile == 1 && cols >= 6 ? 0.11 : 0;
  patch(rows, cols, style.tile, [&](double u, double t) -> Dot {
    const double x = u * 2 - 1, b = abs(x);
    const double half = w * (0.012 + pow(max(0.0, sin(PI * t)), style.power) * (1 + style.flare * (t - 0.5))) *
                        (style.edge ? style.edge(t, x) : 1);
    const double twist = t * style.twist;
    const V3 place = path(t) + side * (x * half * cos(twist)) +
                     n * (half * (style.fold * x * x + x * sin(twist) + style.ripple * sin(17 * t + 5 * x) * b));
    const Colour shade = tint * ((0.59 + 0.54 * sqrt(t)) *
                                 (1 - 0.095 * b + midrib * pow(1 - b, 12) + 0.05 * cos(7 * x + 6 * t)));
    return {place, style.paint ? style.paint(t, x, shade) : shade};
  });
  return path(1);
}

void Brush::bloom(const V3& at, double r, const Colour& colour, int petals, int layers, double cup,
                  const BloomStyle& style) {
  const auto& [axis, heart, point, spread, is_small] = style;
  const Frame around(axis);
  for (int l = 0; l < layers; l++) {
    const double k = double(l) / layers;
    const int n = int(max(3.0, rounded(petals * (1 - 0.35 * k))));
    const bool is_wide = n <= 6 && !is_small;
    for (int i = 0; i < n; i++) {
      const double a = phase + (i + 0.04 * random()) * tau / n + l * golden;
      const double radius = r * (1 - 0.73 * k) * (0.97 + 0.055 * random());
      const double rise = (cup + 0.74 * k + 0.065 * random()) * r;
      LeafStyle petal;
      petal.axis = axis;
      petal.tile = 2;
      petal.arch = r * (0.095 - 0.32 * k);
      petal.fold = 0.33;
      petal.power = point;
      petal.flare = 0.37;
      petal.twist = random() * 0.28;
      petal.ripple = 0.055;
      petal.cols = is_small ? 2 : is_wide ? (close ? 12 : 8) : close ? 6 : 4;
      petal.rows = is_small ? 4 : is_wide ? (close ? 16 : 12) : close ? 9 : 6;
      blade(at + axis * (k * r * 0.13), around(a), radius * spread, rise, radius * std::min(0.67, 4.25 / n),
            colour * (1 - 0.28 * k), petal);
    }
  }
  // The heart sits inside the cup, and a small receptacle closes the base. Steep petals would otherwise leave the heart
  // exposed below the flower.
  bead(at + axis * (r * (0.18 + 0.16 * cup)), r * 0.235 / (1 + 0.55 * cup), r * 0.18, heart,
       {.axis = axis, .rows = 4, .cols = 8});
  bead(at, r * 0.09, r * 0.09, base, {.axis = axis, .rows = 3, .cols = 5, .tile = 0});
  if (!close || is_small || layers >= 3) return;
  for (int i = 0; i < 16; i++) {
    const V3 place = at + around(i * golden) * (0.22 * r * sqrt(i / 16.0)) + axis * (r * (0.34 + 0.1 * rng()));
    bead(place, r * 0.043, r * 0.061, varied(heart), {.rows = 3, .cols = 4});
  }
}

Mesh Brush::finish() {
  Mesh mesh = std::move(batch).geometry();
  const Mesh::Box box = mesh.bounds();
  const double s = p.height / (box.max.y - box.min.y);
  const double scale = s * p.spread * (p.variant == "compact" ? 0.67 : p.variant == "spreading" ? 1.42 : 1);
  const V3 middle = box.middle();
  for (size_t i = 0; i < mesh.corners(); i++) {
    const V3 at = mesh.position(i);
    const double y = (at.y - box.min.y) * s;
    mesh.setPosition(i, {(at.x - middle.x) * scale + y * p.lean, y, (at.z - middle.z) * scale});
  }
  mesh.computeNormals();
  for (const auto& [a, b] : seams_) {
    const V3 normal = (mesh.normal(a) + mesh.normal(b)).normalized();
    mesh.setNormal(a, normal);
    mesh.setNormal(b, normal);
  }
  return mesh;
}

}  // namespace treegen
