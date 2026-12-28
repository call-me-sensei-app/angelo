// What the pieces of a flower have in common: the species, the brush, and the stem that they sit on.
#pragma once
#include "plants/directions.hpp"
#include "plants/surfaces.hpp"
#include "table.hpp"

namespace treegen {

constexpr bool isOneOf(std::string_view word, std::initializer_list<std::string_view> words) {
  return std::ranges::find(words, word) != words.end();
}

// What tables::cover knows about a flower. Lengths are shares of its height.
struct FlowerRow {
  explicit FlowerRow(const Row& cover);
  std::string_view form;
  int count;  // of petals or florets
  double size;
  Colour core;
  std::optional<double> stems, stature;
  double blade_length, blade_width;
};

// Six common wildflowers have leaves of their own: `profiles` in plants/wildflowers.js.
struct WildHabit {
  std::string_view species;
  double stems, stature;  // how many, and the height of the first flower
  std::string_view leaf;
  double width;
};
const WildHabit* wildHabit(std::string_view species);

// The line that a stem follows from the ground up.
class Stem {
 public:
  Stem(const Recipe& recipe, std::string_view form, bool is_wild, double angle, const V3& out, double spread,
       double height, double curve);
  V3 operator()(double t) const;

 private:
  V3 out_, bend_;
  double spread_, height_, curve_, foot_, reach_, lean_, sweep_;
};

struct Flower {
  const Recipe& p;
  const FlowerRow& s;
  const WildHabit* wild;  // null for most
  Surfaces& draw;
  Random& random;
  std::string_view form;
  Colour leaf, core;
};

// One flower with its petals around a centre.
void drawBlossom(Flower& flower, const V3& base, const V3& axis, double radius, const Colour& colour);

// Heads of many florets, or of flowers that hang from the stem. `out` is level and points away from the plant.
// Null for forms that have a single blossom.
using HeadDrawer = void (*)(Flower& flower, const V3& base, const V3& out, double radius, const Colour& colour);
HeadDrawer fieldHead(std::string_view form);      // field_flowers.cpp
HeadDrawer spireHead(std::string_view form);      // inflorescences.cpp
HeadDrawer clusteredHead(std::string_view form);  // blossoms.cpp

// The leaves of one stem. `index` counts the stems.
void drawFieldLeaves(Flower& flower, const Stem& stem, int index);  // field_flowers.cpp
void drawWildLeaves(Flower& flower, const Stem& stem, int index);   // wildflowers.cpp

// Whether the leaves of a field flower all start at the ground.
bool hasBasalLeaves(std::string_view form);

}  // namespace treegen
