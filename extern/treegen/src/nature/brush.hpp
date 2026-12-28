// Draws water plants, fungi, logs and shells: everything in nature/ is made of a few kinds of grids, each of
// which runs around a stem or across a leaf. Ported from nature/brush.js.
#pragma once
#include <functional>

#include "mesh.hpp"
#include "recipe.hpp"
#include "table.hpp"

namespace treegen {

inline constexpr double tau = 2 * PI;
inline const double golden = PI * (3 - std::sqrt(5.0));  // `turn`: the angle from one leaf to the next
inline const V3 upward{0, 1, 0};                         // `up`

inline V3 polar(double a, double r = 1, double y = 0) { return {std::cos(a) * r, y, std::sin(a) * r}; }
constexpr bool isOneOf(std::string_view word, std::initializer_list<std::string_view> list) {
  return std::ranges::find(list, word) != list.end();
}

// Any number that is missing stands for "as usual", which depends on how close the plant is seen.
struct SweepStyle {
  std::optional<int> rows{}, cols{};  // 6 rows, and 10 columns from close by or 7 otherwise
  int tile = 0;                   // of the picture: 0 stem, 1 leaf, 2 petal, 3 fruit
  // Moves a point of the surface: (point, centre, t, angle).
  std::function<V3(const V3&, const V3&, double, double)> sculpt{};
  // Colours it: (t, angle, colour, point). Without it the colour grows lighter along the stem.
  std::function<Colour(double, double, const Colour&, const V3&)> paint{};
};

struct BeadStyle {
  V3 axis = upward;
  std::optional<int> rows{}, cols{};  // 7 and 11 from close by, 5 and 8 otherwise
  double depth = 1, angle = 0;
  int tile = 3;
  std::function<double(double, double)> shape{};  // (z, angle): the radius as a share of the usual one
  std::function<Colour(double, double, const Colour&, const V3&)> paint{};
};

struct LeafStyle {
  // From close by 12 and 6, or 16 and 8 for broad ones. Otherwise 7 and 4, or 10 and 6.
  std::optional<int> rows{}, cols{};
  int tile = 1;
  std::optional<double> arch{};  // a tenth of the length
  double fold = 0.18, curve = 0, twist = 0, power = 0.72, flare = 0, ripple = 0;
  std::function<double(double, double)> edge{};                  // (t, x): the width as a share
  std::function<Colour(double, double, const Colour&)> paint{};  // (t, x, colour)
  std::function<V3(double)> mid{};                               // the midvein
  V3 axis = upward;
  bool is_fine = false;  // never counts as broad
};

struct BloomStyle {
  V3 axis = upward;
  Colour heart = Colour("#e9af32");
  double point = 0.55, spread = 1;
  bool is_small = false;
};

class Brush {
 public:
  using Path = std::function<V3(double)>;
  using Radius = std::function<double(double)>;

  Brush(const Recipe& recipe, const Row& nature);

  // A grid of rows along the growth (t) and columns across it (u). `sample(u, t)` gives a point and its colour,
  // row by row. With `wraps` the last column closes the circle.
  struct Dot {
    V3 place;
    Colour colour;
  };
  // Who also needs the number of the row and column takes `(u, t, j, i)`.
  template <typename Sample>
  void patch(int rows, int cols, int tile, const Sample& sample, bool wraps = false) {
    const uint32_t start = batch.count, across = uint32_t(cols) + 1;
    for (int j = 0; j <= rows; j++) {
      const double t = double(j) / rows;
      for (int i = 0; i <= cols; i++) {
        const double u = double(i) / cols, around = wraps && i == cols ? 0 : u;
        Dot dot;
        if constexpr (std::is_invocable_v<Sample, double, double, int, int>) dot = sample(around, t, j, i);
        else dot = sample(around, t);
        const uint32_t k = batch.count;
        batch.vertex(dot.place, upward, (tile % 2 + 0.024 + 0.952 * u) / 2, ((tile >> 1) + 0.024 + 0.952 * t) / 2,
                     dot.colour);
        if (j && i) batch.quad(k - across - 1, k - across, k, k - 1);
      }
      if (wraps) seams_.emplace_back(start + uint32_t(j) * across, start + uint32_t(j) * across + uint32_t(cols));
    }
  }

  void sweep(const Path& path, const Radius& radius, const Colour& colour, const SweepStyle& style = {});
  void sweep(const Path& path, double radius, const Colour& colour, const SweepStyle& style = {}) {
    sweep(path, [=](double) { return radius; }, colour, style);
  }
  // A straight piece, with 1 row and 7 or 5 columns unless the style says otherwise.
  void stem(const V3& from, const V3& to, double radius, double tip, const Colour& colour, SweepStyle style = {});
  void bead(const V3& at, double w, double h, const Colour& colour, const BeadStyle& style = {});
  // Returns its tip. Draws one number from `rng` for its colour.
  V3 blade(const V3& at, const V3& direction, double length, double rise, double w, const Colour& colour,
           const LeafStyle& style = {});
  V3 blade(const V3& at, double angle, double length, double rise, double w, const Colour& colour,
           const LeafStyle& style = {}) {
    return blade(at, polar(angle), length, rise, w, colour, style);
  }
  void bloom(const V3& at, double radius, const Colour& colour, int petals = 8, int layers = 1, double cup = 0.2,
             const BloomStyle& style = {});

  // Brings the plant to its size and joins the normals where a circle closes.
  Mesh finish();

  // From -1 to 1. The order in which random numbers are drawn decides the shape, so never draw two of them within
  // the arguments of one call: C++ does not say which comes first.
  double random() { return rng() * 2 - 1; }
  Colour varied(const Colour& colour, double amount = 0.28) { return colour * (1 + random() * p.variation * amount); }

  const Recipe& p;
  const Row& m;  // what nature/catalog.js knows about the species
  const std::string_view form;
  const int count;     // of its shoots, leaves, stones or whatever it is made of
  const double width;  // of its leaves, stems or the whole, as a share of the height
  Random rng;
  Batch batch;
  const bool close;  // seen from close by
  const Colour base, accent;
  const double phase;

 private:
  std::vector<std::pair<uint32_t, uint32_t>> seams_;
};

}  // namespace treegen
