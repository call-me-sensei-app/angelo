// The flower of every orchid. Ported from nature/orchid.js.
//
//   orchidFlower   addOrchidFlower   its object of options is an OrchidStyle
#pragma once
#include "nature/brush.hpp"

namespace treegen {

// `[length, width, fullness, angle]`: fullness 0 is a narrow point, 1 a broad rounded petal.
struct Tepal {
  double length, width, fullness;
  std::optional<double> angle{};  // from the top. 2.25 for the lower sepals, 1.35 for the petals
};
struct OrchidStyle {
  Tepal sepal{}, petal{};
  std::string_view lip{};  // trumpet, moth, skirt, tongue, beak, fringe or shell
  Colour tint{};
  std::optional<Colour> petal_tint{}, lip_tint{};  // both the same as `tint`
  Colour throat = Colour("#f4b81f");
  double curl = 0.1, ruffle = 0;
  std::function<Colour(const Colour&, double, double)> blotch{};  // (colour, t, x), for sepals and petals
  double flip = 1;                                                // -1 turns the lip up
  Colour column = Colour("#ffffff");
  bool is_small = false;
  // The lip has its own shape for each group. What is missing depends on that shape.
  std::optional<double> lip_length{}, lip_spread{}, lip_width{};
  double lip_size = 1, lip_wave = 0;                                // of a trumpet, and of a tongue
  std::optional<Colour> lip_vein{}, edge{}, tube{};                 // of a trumpet
  std::function<Colour(const Colour&, double, double)> lip_paint{};  // (colour, t, x), of a skirt or tongue
};
void addOrchidFlower(Brush& b, const V3& at, const V3& axis, double radius, const OrchidStyle& style);

}  // namespace treegen
