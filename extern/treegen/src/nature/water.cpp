// Weeds of the sea, water lettuce, pitcher plants and flytraps. Ported from nature/water.js.
#include "nature/forms.hpp"
#include "nature/sheets.hpp"

namespace treegen {

using std::cos, std::max, std::min, std::pow, std::sin, std::sqrt;

namespace {

// Overlapping spoon-shaped leaves, pleated from the socket to a scalloped rim.
void waterLettuce(Brush& b) {
  for (int i = 0; i < b.count; i++) {
    const double rank = double(i) / b.count, a = b.phase + golden * i;
    const double length = (1 - 0.59 * rank) * (0.92 + b.rng() * 0.15), tilt = 0.13 + 1.32 * rank + 0.06 * b.random();
    const V3 axis = polar(a, cos(tilt), sin(tilt)), normal = polar(a, -sin(tilt), cos(tilt)), side = polar(a + PI / 2);
    const Colour tint = b.varied(b.base.lerp(b.accent, 0.17 + 0.38 * rank));
    b.patch(b.close ? 28 : 18, b.close ? 36 : 24, 1, [&](double u, double t) -> Brush::Dot {
      const double x = 2 * u - 1, rib = cos(6 * PI * x);
      const double wide = b.width * (1.64 - 0.8 * rank) * pow(t, 0.73) * (1.15 - 0.32 * pow(t, 5));
      return {axis * (length * t * (1 - (0.185 * x * x + 0.012 * rib) * pow(t, 3))) + side * (wide * x) +
                  normal * (wide * (0.45 * x * x - 0.38 * t * t + 0.055 * rib)),
              tint * (0.52 + 0.64 * t + 0.12 * rib)};
    });
  }
}

// Many thin sheets with few cells each.
void seaLettuce(Brush& b) {
  const int sheets = int(rounded(b.count * 1.7));
  for (int i = 0; i < sheets; i++) {
    const double a = b.phase + i * golden, k = sqrt(double(i) / sheets);
    b.rng();  // the length that eelgrass has
    const Colour tint = b.varied(b.base.lerp(b.accent, b.rng() * 0.6));
    const double angle = a + 0.5 * b.random(), size = b.width * (1.8 + 1.2 * b.rng()) * (0.85 + 0.25 * k);
    addRuffle(b, polar(a, 0.16 * k), angle, size,
              {.spread = 0.8 + 0.5 * b.rng(), .rise = 1.5 - 1.2 * k + 0.25 * b.random(), .curl = 0.3 + 0.5 * b.rng(),
               .fold = 0.15, .waves = double(2 + i % 2), .seed = i * 2.3 + b.phase, .rows = b.close ? 16 : 10,
               .cols = b.close ? 38 : 26,
               // One or two cells thick: light passes through the free margin.
               .paint = [&](double t, double, double wave) {
                 return tint.lerp(b.accent, 0.55 * t * t) * (0.5 + 0.72 * t + 0.08 * wave);
               }});
  }
}

void eelgrass(Brush& b) {
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + i * golden, l = 0.66 + 0.34 * b.rng();
    const V3 foot = polar(a, sqrt(double(i) / b.count) * 0.31);
    b.blade(foot, a, 0.28, l, b.width, b.base,
            {.rows = b.close ? 24 : 16, .cols = 4, .fold = 0.26, .twist = b.random() * 2.74, .power = 0.32,
             .ripple = 0.1, .mid = [&](double t) {
               return foot + upward * (l * t) + polar(a) * (0.21 * t * t) +
                      polar(b.phase) * (0.063 * sin(t * 7 + i) * t);
             }});
  }
}

void water(Brush& b) {
  if (b.form == "waterLettuce") waterLettuce(b);
  else if (b.form == "wrack") bladderwrack(b);
  else if (b.form == "kelp") giantKelp(b);
  else if (b.form == "lettuce") seaLettuce(b);
  else eelgrass(b);
}

// --- Plants that eat insects ------------------------------------------------

void addPitcher(Brush& b, int i, double a, double l) {
  const double w = b.width, rank = (i + 0.5) / b.count, tilt = 0.039 + 0.33 * rank;
  const V3 d = polar(a), side = polar(a + PI / 2);
  const auto path = [&](double t) {
    return polar(a, 0.047 * rank + tilt * t * (1.84 - 0.84 * t), l * t) + side * (0.029 * sin(i + 2.7 * t) * t);
  };
  const auto radius = [&](double t) { return w * (0.21 + 0.46 * t + 0.32 * pow(t, 13) - 0.081 * sin(t * PI)); };
  const int around = b.close ? 40 : 26;
  b.sweep(path, radius, b.base,
          {.rows = b.close ? 38 : 26, .cols = around, .paint = [&](double t, double q, const Colour&, const V3&) {
             return b.base.lerp(b.accent,
                                0.41 * pow(max(0.0, sin(q * 9 + sin(12 * t))), 6) * t + 0.23 * pow(t, 9));
           }});
  // The dark inside and the rolled rim.
  b.sweep([&](double t) { return path(0.79 + 0.21 * t); }, [&](double t) { return 0.89 * radius(0.79 + 0.21 * t); },
          b.accent * 0.28, {.rows = 6, .cols = around});
  const V3 top = path(1);
  b.patch(7, around, 2, [&](double u, double t) -> Brush::Dot {
    return {top + polar(u * tau) * (w * (1 + 0.085 * cos(t * tau))) + upward * (w * 0.13 * sin(t * tau)),
            b.base.lerp(b.accent, 0.18 + 0.19 * sin(t * PI))};
  }, true);
  // Short, unfurling leaves fill the basal rosette between mature tubes.
  b.blade({}, a + 0.38, 0.09 + 0.19 * rank, l * (0.43 - 0.29 * rank), 0.38 * w, b.base,
          {.arch = 0.065, .fold = 0.52, .twist = 0.34 * sin(a), .power = 0.63});
  // A leaf wing descends from the mouth. The hood is clear of the opening.
  b.patch(19, 3, 1, [&](double u, double t) -> Brush::Dot {
    return {path(t) + d * (radius(t) * (0.93 + u * 0.77 * (1 - pow(t, 6)))), b.base * (0.74 + 0.36 * u)};
  });
  b.patch(b.close ? 26 : 19, b.close ? 24 : 16, 1, [&](double u, double t) -> Brush::Dot {
    const double x = u * 2 - 1, neck = min(1.0, t / 0.39), hood = max(0.0, (t - 0.39) / 0.61);
    return {top + d * (w * (-0.94 + hood * 2.24 * (1 - 0.36 * x * x))) +
                upward * (w * (neck + 0.41 * sin(hood * PI) - hood * (0.19 + 0.2 * x * x))) +
                side * (w * x * (0.34 + 0.93 * square(sin(t * PI)))),
            b.base.lerp(b.accent, 0.76 * pow(1 - t, 3) * (1 - x * x))};
  });
}

// Two halves with teeth along their rims.
void addTrap(Brush& b, const V3& at, double a) {
  const double w = b.width, angle = 0.29 + b.rng() * 0.94;
  const V3 d = polar(a), side = polar(a + PI / 2);
  for (const int sign : {-1, 1}) {
    const auto half = [&](double u, double t) {
      return at + d * (w * (1.89 - 1.87 * cos(PI * u))) + side * (sign * 1.55 * w * sin(PI * u) * t * cos(angle)) +
             upward * (1.55 * w * t * sin(PI * u) * sin(angle));
    };
    b.patch(6, b.close ? 20 : 12, 2, [&](double u, double t) -> Brush::Dot {
      return {half(u, t), b.accent.lerp(b.base, pow(t, 4))};
    });
    for (int j = 1; j < 14; j++) {
      const V3 from = half(j / 14.0, 1), to = from + upward * (w * 0.55) - side * (sign * w * 0.21 * sin(angle));
      b.stem(from, to, w * 0.048, w * 0.001, b.base, {.cols = 3});
    }
  }
}

void carnivores(Brush& b) {
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + i * golden, l = 0.65 + 0.35 * b.rng();
    if (b.form == "pitcher") {
      addPitcher(b, i, a, l);
      continue;
    }
    const double rise = l * (0.39 + 0.63 * b.random());
    addTrap(b, b.blade({}, a, l, rise, b.width * 0.87, b.base, {.arch = 0.14, .fold = 0.24}), a);
  }
}

}  // namespace

Form waterForm(const Row& nature) {
  if (nature.is("kind", "marine") || nature.is("kind", "aquatic")) return water;
  return nature.is("kind", "carnivorous") ? carnivores : nullptr;
}

}  // namespace treegen
