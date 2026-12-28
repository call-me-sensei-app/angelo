// The helpers with which pictures of small plants are drawn. Ported from the top of plants/paint.js.
#pragma once
#include "maths.hpp"
#include "pictures.hpp"

namespace treegen {

// The bytes of a word such as #4e752d, from 0 to 255 and not linear. Painters mix colours like this.
Colour bytesOf(std::string_view hex);

// Draws strokes that grow thinner into one quarter of a picture. Lengths are shares of the quarter, so that a
// seed looks the same at every size.
class Painter {
 public:
  Painter(Canvas& canvas, int quarter, double roughness);
  // From (x, y) with the radius r to (u, v) with the radius s, and from one colour to the other.
  void stroke(double x, double y, double u, double v, double r, double s, const Colour& colour, const Colour& tip);
  void stroke(double x, double y, double u, double v, double r, double s, const Colour& colour) {
    stroke(x, y, u, v, r, s, colour, colour);
  }
  void dot(double x, double y, double r, const Colour& colour) { stroke(x, y, x, y, r, r, colour); }
  // A broad leaf or petal that follows a curved midrib and ends in a point.
  void blade(double x, double y, double dx, double dy, double bow, double width, const Colour& colour);

 private:
  Canvas& canvas_;
  size_t x0_, y0_;
  double cell_, roughness_;
};

// Colours the texels around everything that is drawn, so that filtering does not darken its edges. Thin stems
// on small pictures are widened as well.
void padCutouts(Canvas& canvas, bool fine_stems = false);

}  // namespace treegen
