// Grasses in tufts. Páramo Grass is drawn here, all others in meadow.cpp. Ported from plants/tussock.js.
#include "plants/directions.hpp"
#include "plants/flowers.hpp"
#include "plants/meadow.hpp"
#include "plants/surfaces.hpp"

namespace treegen {

using std::ceil, std::min, std::pow;

namespace {

// The old blades on the outside bend back over the foot of the tuft.
void drawParamo(const Recipe& p, const Row& cover, Sink& sink, Random& random) {
  Surfaces draw(sink, p);
  const bool is_lush = p.variant == "lush";
  const Colour tip(p.tips), leaf = p.variant == "dry" ? Colour(p.leaf).lerp(tip, 0.78) : Colour(p.leaf);
  const int count = int(ceil(cover.number("count") * p.density * (is_lush ? 1.35 : 1)));
  const double size = cover.number("size"), phase = random() * PI * 2;
  BladeStyle style{.shape = 0.49, .fold = 0.48, .ripple = 0.09, .rows = 11, .cols = 2};
  for (int i = 0; i < count; i++) {
    const double age = pow((i + random()) / count, 0.4), a = phase + i * turn;
    const V3 root = ray(a, age * (0.064 + random() * 0.066));
    const V3 direction = ray(a + 0.46 * (random() - 0.5));
    const double reach = (0.046 + 0.35 * age) * (0.42 + random() * 0.88);
    const double arch = (0.216 + random() * 0.289) * pow(age, 2.04);
    const double high = 0.57 + 0.235 * random();
    const double rise = high * (1 - min(1.0, pow(age, 2.4) * 1.29)) + 0.051 * random();
    const bool is_straw = age > (is_lush ? 0.85 : 0.7) + 0.23 * (random() - 0.5);
    Colour colour = leaf.lerp(tip, is_straw ? 0.44 + random() * 0.56 : random() * 0.34);
    colour *= 0.81 + (random() - 0.5) * p.variation;
    const double width = size * (0.45 + 0.82 * random());
    style.torsion = 1.1 * (random() - 0.5);
    style.phase = a;
    draw.blade(root, up, direction, reach, width, rise, arch, colour, style);
  }
  const int heads = int(ceil(p.density * (p.variant == "seeded" ? 23 : is_lush ? 4 : 11)));
  for (int i = 0; i < heads; i++) {
    const double a = phase + i * turn;
    const V3 foot = ray(a, 0.074 * random());
    V3 axis = ray(a, 0.092 + 0.282 * random());
    axis.y = 0.77 + 0.21 * random();
    const Colour colour = tip * (0.53 + 0.51 * random());
    draw.tube(foot, foot + axis, 0.0024, 0.00053, colour, 5);
    for (int j = 0; j < 9; j++) {
      const double t = j / 9.0;
      const V3 start = foot + axis * (0.72 + 0.26 * t);
      V3 step = ray(a + turn * j, (0.05 + random() * 0.079) * (1 - 0.71 * t));
      step.y = 0.032 + 0.037 * random();
      draw.tube(start, start + step, 0.0012, 0.00056, colour, 3);
      for (int k = 0; k < 4; k++) {
        const V3 from = start + step * (0.4 + k * 0.2);
        V3 to = from + ray(a + k * turn, 0.012 * random());
        to.y += 0.009 + 0.018 * random();
        draw.tube(from, to, 0.0028, 0.0005, colour, 4);
      }
    }
  }
}

}  // namespace

void drawTussock(const Recipe& recipe, Sink& sink, Random& random, bool is_picture) {
  if (!recipe.density) return;
  Recipe unit = recipe;
  unit.height = 1;
  const Row& cover = tables::cover(recipe.species);
  if (cover.is("form", "paramo")) drawParamo(unit, cover, sink, random);
  else drawMeadow(unit, cover, sink, random, is_picture);
}

}  // namespace treegen
