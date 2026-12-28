// What stands for a small plant that is seen from afar: one to four cards with its picture. Ported from
// plants/cards.js.
#include "plants/kinds.hpp"
#include "plants/wild_plan.hpp"

namespace treegen {

// A cross and a star meet at the root. The four cards of a hash stand apart in pairs, so that the plant keeps its
// volume.
Mesh growCards(const Recipe& p) {
  const int cards = p.planes == "flat" ? 1 : p.planes == "cross" ? 2 : p.planes == "hash" ? 4 : 3;
  Batch batch;
  if (!(p.density > 0)) return std::move(batch).geometry();
  Random random(p.seed);
  const double height = p.height * (p.variant == "short" ? 0.58 : 1),
               width = height * p.spread * cutoutReach(p.species);
  const int first = int(random() * 4);
  for (int i = 0; i < cards; i++) {
    const double angle = cards == 4 ? i % 2 * PI / 2 : i * PI / cards;
    const V3 side{std::cos(angle), 0, std::sin(angle)}, normal{-side.z, 0, side.x};
    const double offset = cards < 4 ? 0 : i < 2 ? -0.24 : 0.24, tilt = cards == 1 ? 0 : i % 2 ? 0.13 : -0.13;
    const double top = height * (i ? 1 + (random() - 0.5) * p.variation * 0.28 : 1);
    const int quarter = (first + i) % 4;
    for (int y = 0; y <= 1; y++)
      for (const double x : {-1.0, 1.0}) {
        V3 place = side * (width * x) + normal * (width * (offset + y * tilt));
        place.y = top * (y ? 1 : -0.025);
        place.x += p.lean * top * y;
        const V3 out = (V3{0, 1, 0} + side * (x * 0.46) + normal * 0.13).normalized();
        const Colour shade = Colour::grey((y ? 1.14 : 0.56) * (1 + (random() - 0.5) * p.variation * 0.33));
        batch.vertex(place, out, (quarter % 2 + 0.5 + x * 0.5) * 0.5, (quarter / 2 + y) * 0.5, shade);
      }
    const uint32_t k = batch.count - 4;
    batch.quad(k, k + 1, k + 3, k + 2);
  }
  return std::move(batch).geometry();
}

}  // namespace treegen
