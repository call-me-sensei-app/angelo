// Fruit and leaves of crops, and the skins that they are covered with. Ported from plants/crop-surfaces.js.
#pragma once
#include "pictures.hpp"
#include "plants/surfaces.hpp"

namespace treegen {

struct PodStyle {
  double flat, seeds;  // its depth as a share of its width, and how many seeds swell it
  double bend, beak, full;
};

// The model and its picture are made by the same calls. Kinds of fruit and leaves go by words such as "berry".
class CropSurfaces : public Surfaces {
 public:
  using Surfaces::Surfaces;

  // Grows along `axis` to both sides of its centre. A "root" or "onion" starts at the ground.
  void fruit(const V3& centre, const V3& axis, double radius, double height, const Colour& colour,
             std::string_view kind);
  // A leaf with a midrib, side veins and a rim that may be toothed or crinkled.
  void lamina(const V3& base, const V3& direction, double length, double width, double rise, double arch,
              const Colour& colour, std::string_view kind, double phase);
  // A cupped leaf of a cabbage. It starts under the head, climbs one side and folds over the crown.
  void wrap(double phase, double radius, double reach, const Colour& colour);
  // A smooth, flattened pod with gentle swellings and a beak, which bends towards `face`.
  void pod(const V3& base, const V3& direction, const V3& face, double length, double radius, const Colour& colour,
           const PodStyle& style);

 private:
  void palmate(const V3& base, const V3& direction, double length, double width, double rise, double arch,
               const Colour& colour, std::string_view kind, double phase);
  // One corner of a grid, joined with those before it and below.
  void corner(const V3& position, const Colour& colour, int panel, double u, double v, int column, int row,
              int columns);
};

// Puts the veins and the skin of a crop in place of the usual leaf and pollen: `cropFinish`.
void paintCropSkins(Canvas& canvas, const Recipe& recipe, std::string_view form);

}  // namespace treegen
