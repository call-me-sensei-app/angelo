// Pictures of whole small plants. The lower left, lower right and upper left quarter of a picture show the
// plant from three sides. The upper right one holds the surfaces that its leaves are covered with.
#pragma once
#include <string_view>

#include "mesh.hpp"
#include "pictures.hpp"

namespace treegen {

// A picture whose colours and roughness are laid over what is projected.
struct Cloth {
  const std::vector<uint8_t>& albedo;
  const std::vector<uint8_t>& orm;
  int stride;
  double origin, scale;
};

// Draws the same stream of surfaces that makes the model into the picture, once from every side: `projectedAtlas`
// in plants/crop-atlas.js. Quads may only refer to the last 256 corners.
class ProjectedAtlas : public Sink {
 public:
  ProjectedAtlas(Canvas& canvas, const Recipe& recipe, double spread, int views, const Cloth* cloth = nullptr,
                 double height_scale = 1);
  void vertex(const V3& p, const V3& n, double u, double v, const Colour& c) override;
  void quad(uint32_t a, uint32_t b, uint32_t c, uint32_t d) override;
  void tri(uint32_t a, uint32_t b, uint32_t c) override;

 private:
  struct Corner {
    float x, y, z, r, g, b, u, v;
  };
  struct View {
    int x, y;
    double c, s;
    std::vector<Corner> corners;
  };
  void triangle(const View& view, uint32_t a, uint32_t b, uint32_t c);

  Canvas& canvas_;
  const Recipe& recipe_;
  const Cloth* cloth_;
  std::vector<float> depth_;
  std::vector<View> views_;
  double cell_, scale_, height_;
};

// Fills the upper right quarter with four surfaces: leaf, petal, marked petal and pollen. `form` is the shape of
// the flower. From plants/flower-surface.js.
void paintFlowerSurface(Canvas& canvas, const Recipe& recipe, std::string_view form, bool is_grass = false);

}  // namespace treegen
