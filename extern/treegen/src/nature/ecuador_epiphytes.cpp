// Air plants, bromeliads and a cactus that live on the trees of Ecuador. Ported from nature/ecuador-epiphytes.js.
#include "nature/forms.hpp"
#include "nature/organs.hpp"

namespace treegen {

using std::abs, std::cos, std::max, std::min, std::pow, std::sin, std::sqrt;

namespace {

// Ball moss. Wiry threads leave the centre in every direction and curl back.
void ballMoss(Brush& b) {
  const Colour grey = b.base.lerp(Colour("#a3b094"), 0.7);
  const int threads = b.count * 3;
  for (int i = 0; i < threads; i++) {
    const double y = 1 - 1.62 * (i + 0.5) / threads, a = b.phase + i * golden;
    const V3 dir = polar(a, sqrt(max(0.0, 1 - y * y)), y);
    const double length = 0.44 * (0.72 + 0.45 * b.rng()), curl = 0.5 + 0.6 * b.rng();
    // Tips hook back towards the plant, whichever way the leaf set out.
    const V3 down = (polar(a + 1.9 + 0.9 * b.random(), 1, -0.45) + dir * -0.5).normalized();
    const Colour tint = b.varied(grey.lerp(b.accent, 0.4 * b.rng()), 0.5);
    addStrand(b, [&](double t) {
      return dir * (length * (t - 0.42 * curl * t * t)) + down * (length * curl * (0.5 * t * t + 0.12 * t * t * t));
    }, 0.017, tint, {.rows = 6, .side = polar(a + PI / 2, 1, 0.5 * b.random())});
  }
  const Colour husk = b.accent.lerp(Colour("#8a6a4a"), 0.5);
  for (int i = 0; i < 9; i++) {
    // Thin upright stalks end in a few small bracts and seed capsules.
    const double a = b.phase + i * golden;
    const V3 dir = polar(a, 0.42 * sqrt(i / 9.0), 1).normalized(), tip = dir * (0.47 + 0.08 * b.random());
    b.stem(dir * 0.1, tip, 0.0055, 0.0035, grey.lerp(Colour("#8c7a52"), 0.4), {.cols = 4});
    for (int k = 0; k < 2; k++)
      addPulp(b, tip, (dir + polar(a + k * 2.6) * 0.35).normalized(), 0.085, 0.0095, 0.0095, husk,
              {.neck = 0.7, .keel = 0, .rows = 4, .cols = 5});
  }
}

// Tillandsia tectorum. Long white hairs give every thin leaf a fuzzy coat.
void snowball(Brush& b) {
  const Colour snow("#e9ede4"), silver = b.base.lerp(Colour("#9db39a"), 0.4).lerp(snow, 0.5);
  for (int i = 0; i < b.count; i++) {
    const double t = (i + 0.5) / b.count, a = b.phase + i * golden;
    const double length = 0.5 * (1 - 0.32 * t) * (0.88 + 0.24 * b.rng());
    const V3 dir = polar(a, 1, -0.55 + 3.2 * pow(t, 1.5)).normalized(), side = polar(a + PI / 2);
    V3 out = side.cross(dir).normalized();
    if (out.y < 0) out = -out;
    // Soft leaves arch over, and each sweeps a little to one side.
    const double bend = 0.7 - 0.3 * t, swing = 0.55 * b.random();
    const auto path = [&](double s) {
      return dir * (length * s) + out * (bend * length * (0.9 * s - 1.6 * s * s)) + side * (swing * length * s * s);
    };
    b.patch(7, 2, 3, [&](double u, double s) -> Brush::Dot {
      const double x = 2 * u - 1;
      return {path(s) + side * (x * 0.019 * pow(1 - s, 0.75) + 0.0001) + out * (0.011 * abs(x) * (1 - s)),
              silver * (0.72 + 0.34 * s + 0.08 * abs(x))};
    });
    for (int k = 0; k < 46; k++) {
      const int sign = k % 2 ? 1 : -1;
      const double s = 0.06 + 0.93 * k / 46, q = sign * (0.9 + 0.35 * b.random());
      const V3 hair = (side * sin(q) + out * (cos(q) * 0.8) + dir * 1.25).normalized();
      addNeedle(b, path(s) + side * (sign * 0.015 * pow(1 - s, 0.75)), hair,
                0.019 * (1 - 0.3 * s) * (0.7 + 0.6 * b.rng()), 0.0045, snow, dir);
    }
  }
}

// Spikes that arch over the rim and hang, with a violet flower on every third bract.
void addPendants(Brush& b) {
  for (int i = 0; i < 10; i++) {
    const double a = b.phase + golden * i, h = 0.21 + b.random() * 0.151;
    const auto path = [&](double t) { return polar(a, 0.66 * t, h * t + 0.221 * sin(PI * t) - 0.424 * t * t); };
    b.sweep(path, 0.006, b.accent, {.rows = 10});
    for (int k = 0; k < 6; k++) {
      const V3 tip = b.blade(path(0.763 + k * 0.044), a + k * golden, 0.053, -0.063, 0.018, b.accent, {.fold = 0.92});
      if (k % 3 == 0)
        b.bloom(tip, 0.021, Colour("#ac49af"), 3, 1, 0.62, {.axis = polar(a, 1, -1).normalized(), .is_small = true});
    }
  }
}

// A neat cylinder of pressed bracts: green with brown stripes, red above.
void addCylinder(Brush& b) {
  const Colour white("#fff8dc"), brown("#5b2f1e"), flame("#ff7a3a"), pale = b.base.lerp(Colour("#cfe0a0"), 0.55);
  const auto top = [&](double t) { return polar(b.phase, 0.03 * t, t * 0.97); };
  b.sweep(top, [](double t) { return t < 0.5 ? 0.012 : 0.029 * sqrt(max(0.02, 1 - pow((t - 0.5) / 0.5, 4))); }, b.base,
          {.rows = 14, .cols = 8, .tile = 3});
  for (int i = 0; i < 9; i++)
    b.blade(top(0.12 + 0.045 * i), b.phase + i * golden, 0.05, 0.1, 0.02, b.base,
            {.rows = 5, .cols = 4, .arch = -0.01, .fold = 0.7});
  for (int j = 0; j < 78; j++) {
    const double t = j / 78.0, a = b.phase + j * golden, fade = sqrt(max(0.05, 1 - pow(t, 5)));
    const bool is_green = t < 0.66;
    b.blade(top(0.5 + 0.47 * t) + polar(a, 0.024 * fade), a, 0.0125 * fade, 0.062, 0.0215 * fade + 0.004,
            is_green ? pale : b.accent.lerp(flame, 0.3 * b.rng()),
            {.rows = 4, .cols = 6, .tile = 3, .arch = -0.002, .fold = 0.42, .power = 0.42, .flare = -0.4,
             .paint = [&](double, double x, const Colour& c) {
               return is_green && abs(cos(x * 7)) < 0.45 ? c.lerp(brown, 0.72) : c * 1.1;
             }});
    if (t > 0.12 && t < 0.6 && j % 7 == 3)
      addTrumpet(b, top(0.53 + 0.47 * t) + polar(a, 0.03), polar(a, 1, 0.7).normalized(), 0.05, 0.009, white,
                 {.flare = 1.2, .lobes = 3, .rows = 3, .cols = 6});
  }
}

// A cone of bracts on a leafy stalk.
void addCone(Brush& b) {
  const bool is_banded = b.form == "chantinii";
  const Colour yellow("#ffc40b");
  const auto path = [&](double t) { return polar(b.phase, 0.053 * t, t * 0.948); };
  b.sweep(path, 0.016, b.base);
  for (int i = 0; i < 7; i++)
    b.blade(path(0.54 + 0.036 * i), b.phase + golden * i, 0.227, is_banded ? (i < 4 ? -0.159 : 0.079) : 0.114, 0.047,
            b.accent, {.fold = 0.663, .power = 0.648});
  const int bracts = is_banded ? 28 : 63;
  for (int j = 0; j < bracts; j++) {
    const double t = double(j) / bracts, a = b.phase + j * golden;
    const V3 tip = b.blade(path(0.691 + 0.309 * t), a, (is_banded ? 0.074 : 0.133) * (1 - 0.779 * t * t * t), 0.069,
                           0.034, b.accent.lerp(yellow, pow(t, 1.19)), {.rows = 6, .fold = 0.768, .power = 0.567});
    if (is_banded && j % 3 == 0) b.blade(tip, a, 0.029, 0.047, 0.018, yellow, {.fold = 0.93});
  }
}

void bromeliad(Brush& b) {
  const std::string_view f = b.form;
  const bool is_red = f == "sanguinea", is_banded = f == "chantinii", is_pendant = f == "complanata";
  const Colour white("#fff8dc");
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + i * golden, t = double(i) / b.count;
    const double tilt = (is_red ? -0.236 : is_pendant ? -0.871 : is_banded ? 0.136 : -0.167) +
                        t * (is_red ? 1.231 : is_pendant ? 2.394 : 1.512);
    const double length = (is_red ? 0.704 - 0.459 * t : 0.676 - 0.131 * t) * (0.867 + 0.228 * b.rng());
    const bool is_inner = is_red && t > 0.484;
    LeafStyle leaf{.rows = is_banded ? 30 : 13, .cols = 6, .arch = 0.179 * (1 - 0.816 * t), .fold = 0.464,
                   .twist = b.random() * 0.267, .power = 0.433, .flare = -0.364};
    if (is_banded)
      leaf.paint = [&](double s, double x, const Colour& c) {
        return c.lerp(white, cos(44 * s + x * 0.88) > 0.498 ? 0.517 : 0.014);
      };
    if (is_red && !is_inner)
      leaf.paint = [&](double s, double, const Colour& c) { return c.lerp(b.accent, 0.735 * pow(1 - s, 3)); };
    b.blade({}, a, length * cos(tilt), length * sin(tilt), b.width, is_inner ? b.accent : b.base, leaf);
  }
  // Tubular flowers sit deep in the cup and rise from its floor.
  for (int i = 0; is_red && i < 11; i++) {
    const double a = b.phase + i * golden, r = 0.045 * sqrt(i / 11.0);
    addTrumpet(b, polar(a, r * 0.5, 0.02), polar(a, 0.16 + r, 1).normalized(), 0.215 - 0.05 * (i / 11.0), 0.0115,
               Colour("#ffc40b").lerp(white, 0.25 * b.rng()),
               {.flare = 1.15, .lobes = 3, .rows = 4, .cols = 6, .cut = 0.3});
  }
  if (is_pendant) addPendants(b);
  else if (f == "monostachia") addCylinder(b);
  else if (!is_red) addCone(b);
}

// Rhipsalis. Threads thinner than a pencil lead fork again and again as they hang, with small translucent berries along
// the younger stems.
void addThread(Brush& b, const V3& at, double a, double length, double r, int depth) {
  const bool is_first = depth == 3;
  const double drift = 0.1 * b.random(), fan = (is_first ? 0.17 : 0.045) * b.rng();
  const auto path = [&](double t) {
    return at + polar(a) * (fan * sin(min(1.0, t * 1.6) * PI * 0.5)) +
           polar(a + PI / 2) * (length * drift * sin(3 * t)) +
           upward * ((is_first ? 0.05 * sin(PI * min(1.0, t * 1.4)) : 0) - length * t);
  };
  b.sweep(path, [&](double t) { return r * (1 - 0.12 * t); }, b.varied(b.base.lerp(Colour("#86a85c"), 0.4), 0.4),
          {.rows = is_first ? 7 : 4, .cols = 3, .tile = 3});
  for (int k = 0; depth < 2 && k < 2; k++) {
    if (b.rng() >= 0.3) continue;
    const V3 out = polar(b.rng() * 6.28);
    b.bead(path(0.2 + 0.7 * b.rng()) + out * (r * 2), r * 2.1, r * 2.3, b.accent.lerp(Colour(), 0.35),
           {.rows = 4, .cols = 6, .paint = [](double, double, const Colour& c, const V3&) { return c * 1.05; }});
  }
  if (!depth) return;
  const int forks = b.rng() < 0.25 ? 3 : 2;
  for (int k = 0; k < forks; k++) {
    const double dir = a + (k - (forks - 1) / 2.0) * 1.7 + 0.5 * b.random();
    addThread(b, path(1), dir, length * (0.55 + 0.45 * b.rng()), r * 0.86, depth - 1);
  }
}

void mistletoeCactus(Brush& b) {
  const int starts = int(std::ceil(b.count * 0.68));
  for (int i = 0; i < starts; i++) {
    const double a = b.phase + i * golden;
    addThread(b, polar(a, 0.05 * sqrt(double(i) / starts)), a, 0.27 * (0.6 + 0.6 * b.rng()), b.width * 0.68, 3);
  }
}

}  // namespace

Form ecuadorEpiphyteForm(const Row& nature) {
  const std::string_view f = nature.text("form");
  if (f == "recurvata") return ballMoss;
  if (f == "tectorum") return snowball;
  if (isOneOf(f, {"monostachia", "complanata", "conifera", "sanguinea", "chantinii"})) return bromeliad;
  return f == "baccifera" ? mistletoeCactus : nullptr;
}

}  // namespace treegen
