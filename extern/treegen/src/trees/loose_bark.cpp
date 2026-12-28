// What stands off the bark of a trunk: sheets that peel, woody knobs, needles and prickles. Ported from peeling.js and
// from `spikeTrunk` in trunk-base.js.
#include <algorithm>
#include <array>

#include "junction.hpp"

namespace treegen {

// Every sheet hangs from an edge between two corners of the trunk.
void Wood::peel() {
  const Recipe& p = p_;
  const std::string_view type = p.bark_type, name = p.species;
  const bool is_paper = type == "scroll" || type == "paper", is_shaggy = type == "shaggy";
  const bool is_fibre = type == "stringybark" || type == "fibrous";
  const int segments = int(trunk_.path.size()) - 1, sides = trunk_.sides;
  if (!(is_paper || is_shaggy || is_fibre || type == "ribbon") || !p.peel_amount || !p.peel_lift || segments < 10) return;
  // The stripes of snakebark are colour, not loose bark.
  if (name == "Red Snakebark Maple" || name == "Ant Tree") return;
  const bool is_hickory = is_shaggy && (name == "Shagbark Hickory" || name == "Shellbark Hickory");
  const bool is_gum = tables::scaffolds(name).has("adultLength") && !is_paper && !is_shaggy;
  const bool has_tatters = name == "Kōtukutuku";  // far longer than the curls of a birch
  Random draw(p.seed + 80731);
  const Mesh& mesh = batch.mesh;
  const int amount = int(rounded((is_hickory ? 1 : p.peel_amount) *
                                 (is_fibre ? 90 : has_tatters ? 150 : is_paper ? 46 : is_hickory ? 120 : 34) * (p.isCloseup() ? 1 : 0.57)));
  for (int i = 0; i < amount; i++) {
    const double t = p.bark_transition < 1 ? p.bark_transition * (is_gum ? 0.66 + 0.56 * draw() : 0.5 + 0.54 * draw())
                                           : (is_hickory ? 0.03 : 0.12) + 0.6 * draw();
    const int row = std::min(segments - 1, std::max(2, int(rounded(t * segments))));
    const int columns = is_paper ? 4 : is_fibre ? 1 : 3, rows = is_paper ? 9 : is_hickory ? 5 : 7;
    const int side = int(draw() * (sides - columns));
    const double roll = has_tatters ? 0.35 + 2.4 * square(draw()) : is_paper ? 0.9 + draw() * 1.9 : is_hickory ? 0.8 : is_shaggy ? 1.35 : 0.47;
    const double width_of = has_tatters ? 1.5 : is_paper ? 0.62 : is_hickory ? 0.95 : is_shaggy ? 1.9 : is_fibre ? (is_gum ? 0.8 : 1.5) : 3.75;
    const double length = std::min({p.height * 0.21, p.radius * (0.6 + draw()) * width_of, p.height * t * 0.86});
    const auto corner = [&](int at_row, int column) { return size_t(at_row * (sides + 1) + column); };
    const V3 axis = (mesh.position(corner(row + 1, side)) - mesh.position(corner(row - 1, side))).normalized();
    const double fraction = has_tatters ? 0.2 + 0.45 * draw()
                                        : (is_fibre ? (is_gum ? 0.6 : 0.19) : is_paper ? 0.89 : 0.66) * (0.69 + 0.3 * draw());
    // The ribbons of eucalypts hang from the upper edge of the old bark. They follow the trunk down, bow out and curl.
    const double drop = length / mesh.position(corner(row + 1, side)).distanceTo(mesh.position(corner(row, side)));
    const double twist = is_gum ? (draw() - 0.5) * 2 : 0;
    // Loose fibre stays close to the trunk and keeps the colour of its bark.
    const double lift = p.peel_lift * length * (is_gum && is_fibre ? 0.3 : 1);
    const Colour shade = (is_gum && is_fibre ? Colour(1.12, 1.04, 0.95) : is_gum ? Colour(1.08, 0.96, 0.82) : Colour(1.16, 0.95, 0.73)) *
                         ((is_hickory ? 0.8 : 0.72) + draw() * 0.55);
    for (int j = 0; j <= rows; j++) {
      const double q = double(j) / rows;
      for (int k = 0; k <= columns; k++) {
        const size_t a = corner(row, side), b = a + size_t(k);
        const double z = q * (0.93 + 0.07 * std::sin(k * 5.3 + i)), angle = z * roll, across_share = double(k) / columns;
        const double width = fraction * (1 - z * (0.23 + 0.1 * std::sin(j * 4 + i)));
        const V3 normal = mesh.normal(a).lerp(mesh.normal(b), width).normalized();
        const double u = mesh.uvs[2 * a] + width * (double(mesh.uvs[2 * b]) - mesh.uvs[2 * a]);
        const double v = mesh.uvs[2 * a + 1] - length * z / p.bark_scale;
        if (is_gum) {
          const double level = std::max(0.2, row - drop * z);
          const int lower = int(level);
          const auto ring = [&](int r) {
            return mesh.position(corner(r, side)).lerp(mesh.position(corner(r, side + columns)), width * k / columns);
          };
          const V3 across = (ring(row) - ring(row - 1)).cross(normal).normalized();
          const double out = 0.055 * std::sin(PI * std::pow(z, 0.8)) + 0.045 * z + 0.02 * twist * z * (across_share - 0.5);
          const V3 point = ring(lower).lerp(ring(lower + 1), level - lower) + normal * (lift * out + 0.002 * z) +
                           across * (length * 0.045 * twist * std::sin(3.3 * z) * z);
          batch.vertex(point, normal, u, v, shade);
        } else {
          V3 point = mesh.position(a).lerp(mesh.position(b), width) + axis * (-length * std::sin(angle) / roll) +
                     normal * (p.peel_lift * length * (is_fibre ? 0.16 : 1) *
                               ((1 - std::cos(angle)) / roll * (is_shaggy && !is_hickory ? 0.45 : 1) + 0.09 * z +
                                0.042 * z * std::sin(PI * k / columns)));
          if (has_tatters) {
            // Thin sheets flutter, twist and tear to a ragged end.
            point += axis.cross(normal) * (length * z * (0.1 * std::sin(5 * z + i) + 0.16 * std::sin(i * 2.3) * z));
            point += normal * (length * z * (0.09 * std::sin(7 * z + 1.7 * i) + 0.1 * std::sin(i * 1.9 + 4 * z) * (across_share - 0.5)));
            if (j == rows) point += axis * (length * 0.03 * std::sin(k * 2.6 + i));
          }
          if (p.habit != "uprooted") point.y = std::max(0.001, point.y);
          batch.vertex(point, (normal * std::cos(angle) + axis * std::sin(angle)).normalized(), u, v, shade);
        }
        const uint32_t last = batch.count - 1, wide = uint32_t(columns);
        if (j && k) batch.quad(last - wide - 2, last - 1, last, last - wide - 1);
      }
    }
  }
}

// Every knob is a small cone, and every needle a thin one in a ring around the stem.
void Wood::growArmour() {
  struct Armour {
    std::string_view species;
    int count, needles;
    double width, length, top;
    Colour tone;
  };
  static const Armour kinds[] = {
      {"Knob Thorn", 74, 0, 0.036, 0.06, 0.62, {0.92, 0.86, 0.8}},
      {"Small Knobwood", 64, 0, 0.026, 0.046, 0.66, {1.02, 0.98, 0.93}},
      {"Sacred Coral Tree", 34, 0, 0.018, 0.026, 0.7, {0.72, 0.68, 0.64}},
      {"Ceiba insignis", 120, 0, 0.021, 0.037, 0.8, {0.75, 0.72, 0.68}},
      {"Peach Palm", 560, 28, 0.0035, 0.062, 0.94, {0.2, 0.18, 0.17}},
      {"Bactris major", 330, 15, 0.0028, 0.05, 0.93, {0.24, 0.2, 0.18}},
  };
  const Recipe& p = p_;
  const int segments = int(trunk_.path.size()) - 1, sides = trunk_.sides;
  const Armour* kind = std::ranges::find(kinds, std::string_view(p.species), &Armour::species);
  if (kind == std::end(kinds) || segments < 10) return;
  Random draw(p.seed + 50311);
  const Mesh& mesh = batch.mesh;
  const bool is_needle = kind->needles;
  const int amount = int(rounded(kind->count * (p.isCloseup() ? 1 : 0.6))), columns = is_needle ? 2 : 6, rows = is_needle ? 1 : 2;
  for (int i = 0; i < amount; i++) {
    const double t = is_needle ? (i / kind->needles + 0.5 + 0.1 * draw()) / std::ceil(double(amount) / kind->needles) : (i + draw()) / amount;
    const double along = segments * kind->top * (0.02 + 0.98 * t);
    const int row = std::min(segments - 1, int(along)), side = int(draw() * sides);
    const size_t a = size_t(row * (sides + 1) + side), above = a + size_t(sides) + 1;
    const double f = along - row, g = draw();
    const auto between = [&](V3 (Mesh::*what)(size_t) const) {
      return (mesh.*what)(a).lerp((mesh.*what)(a + 1), g).lerp((mesh.*what)(above).lerp((mesh.*what)(above + 1), g), f);
    };
    const V3 point = between(&Mesh::position), normal = between(&Mesh::normal).normalized();
    const V3 axis = (mesh.position(above) - mesh.position(a)).normalized(), across = axis.cross(normal).normalized();
    const double size = 0.6 + 0.7 * draw(), u = mesh.uvs[2 * a], v = mesh.uvs[2 * a + 1];
    const double lean = is_needle ? 0.55 * (draw() - 0.6) : 0.12 * draw();
    const V3 tip = normal + axis * lean + across * (is_needle ? 0.5 * (draw() - 0.5) : 0);
    for (int j = 0; j <= rows; j++) {
      const double girth = kind->width * size * (is_needle ? 1 - 0.9 * j : std::array{1.15, 0.62, 0.05}[size_t(j)]);
      const double reach = kind->length * size * (is_needle ? j : std::array{-0.1, 0.34, 1.0}[size_t(j)]);
      for (int k = 0; k <= columns; k++) {
        const double angle = k * 2 * PI / columns;
        const V3 out = across * std::cos(angle) + axis * std::sin(angle);
        batch.vertex(point + tip * reach + out * girth, (out + normal * 0.6).normalized(), u + 0.03 * k, v + 0.04 * j, kind->tone);
        const uint32_t last = batch.count - 1, wide = uint32_t(columns);
        if (j && k) batch.quad(last - wide - 2, last - wide - 1, last, last - 1);
      }
    }
  }
}

void Wood::growPrickles() {
  const Recipe& p = p_;
  if (p.species != "Sandbox Tree" || p.habit == "sapling") return;
  Random draw(p.seed + 90127);
  const int rows = int(trunk_.path.size()) - 1, amount = p.isCloseup() ? 1500 : 750;
  for (int i = 0; i < amount; i++) {
    const double row = std::min(rows - 2.0, 1 + rows * 0.8 * std::pow(draw(), 1.2));
    const Surface bark = surface(row, draw() * (trunk_.sides - 0.01));
    const V3 out = bark.normal, side = V3{-out.z, 0, out.x}.normalized(), rise = out.cross(side);
    const double size = p.radius * (0.036 + 0.036 * draw());
    for (int j = 0; j < 2; j++)
      for (int k = 0; k <= 3; k++) {
        const double a = k * 2 * PI / 3;
        const V3 around = side * std::cos(a) + rise * std::sin(a);
        V3 point = bark.position + around * (j ? 0.04 * size : size) + out * (j ? 2.6 * size : -0.3 * size);
        point.y = std::max(0.001, point.y);
        batch.vertex(point, (around + out * 0.45).normalized(), k / 24.0, j / 12.0, {0.3, 0.27, 0.25});
        const uint32_t last = batch.count - 1;
        if (j && k) batch.quad(last - 5, last - 4, last, last - 1);
      }
  }
}

}  // namespace treegen
