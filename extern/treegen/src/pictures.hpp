// The pictures that lie on a plant: colour, normals, and how rough and shaded it is.
#pragma once
#include <cstdint>
#include <vector>

#include "recipe.hpp"

namespace treegen {

// Red, green, blue and alpha, row by row, and smaller copies if they have to be made in a special way.
struct Picture {
  int size = 0;
  std::vector<uint8_t> texels;
  std::vector<std::vector<uint8_t>> smaller;  // each half as wide as the one before
};

struct Maps {
  Picture albedo, normal, orm;  // the last holds occlusion, roughness, metal, and height in alpha
};

// What a painter fills: `{ n, albedo, orm, height }` in the JavaScript version. Bytes are clamped when they are
// written, see `toByte`.
struct Canvas {
  explicit Canvas(int n) : n(n), albedo(size_t(n) * n * 4), orm(size_t(n) * n * 4), height(size_t(n) * n) {}
  int n;
  std::vector<uint8_t> albedo, orm;
  std::vector<float> height;
  bool has_fruit_patch = false;  // white texels in the corner, for fruit that are models with colours of their own
};

// The smaller copies of a picture of leaves that is cut out by its alpha. Thin needles keep their share of the
// picture at every size: `foliageMips` in foliage-mips.js.
std::vector<std::vector<uint8_t>> foliageMips(const std::vector<uint8_t>& texels, int size, bool is_tree);

// Turns a painted canvas into the three pictures: the second half of `generateMaps` in maps.js.
enum class Surface { bark, stone, leaf, cut };  // `cut` is the end grain of wood
Maps finishMaps(Canvas canvas, Surface surface, bool is_tree);

// A single white texel, for parts that need no picture.
Maps plainMaps();

}  // namespace treegen
