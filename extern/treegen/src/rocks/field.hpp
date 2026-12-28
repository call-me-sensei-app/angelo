// The solid that a rock is cut from: a seeded field in space, so that joints, bedding and colour run on
// around every corner. All distances are relative to the size of the rock. Ported from rocks/field.js.
#pragma once
#include "maths.hpp"
#include "recipe.hpp"

namespace treegen {

// Six charts are projected onto the same solid. The padding carries the pattern past their borders.
inline constexpr double inset = 0.044;
V3 project(int face, double u, double v);

class StoneField {
 public:
  explicit StoneField(const Recipe& recipe);

  struct Sample {
    double x, y, z;
    double warp, band, bed, cut, crack, lip, pit, macro;
    double dish, ripple;  // of broken glass
    double radius;
  };
  Sample sample(const V3& direction) const;

  // Smooth, from -1 to 1. `f` is how many bumps there are per unit.
  double noise(double x, double y, double z, double f) const;
  // The same at a whole place, without smoothing.
  double lattice(int x, int y, int z) const { return data_[size_t((x + 157 * y + 4751 * z) & 65535)]; }

 private:
  const Recipe recipe_;
  std::vector<float> data_;
  std::vector<V3> planes_;
  // A dish that a blow broke out of glass, and the place of the blow.
  struct Scar {
    V3 middle;
    double size;
    V3 blow;
  };
  std::vector<Scar> scars_;
  double round_, fracture_, weather_;
  double lean_, tilt_, nx_, nz_, split_, secondary_;
  bool is_column_, is_glass_, is_slab_;
};

}  // namespace treegen
