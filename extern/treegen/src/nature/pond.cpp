// Plants of ponds: water lilies, lotus, duckweed, water hyacinth, hornwort, cattail, bulrush, arrowhead, water poppy
// and alligator flag. Ported from nature/pond.js.
#include "nature/forms.hpp"
#include "nature/parts.hpp"

namespace treegen {

using std::abs, std::cos, std::max, std::min, std::pow, std::sin, std::sqrt;

namespace {

const Colour gold("#f4bd2c"), white("#ffffff");

// --- Lilies -----------------------------------------------------------------

// Whorls run from the outside in.
const std::vector<Whorl> water_lily = {
    {8, 1.08, 1.45, 1, 0.23}, {8, 0.8, 1.08, 0.95, 0.22}, {8, 0.55, 0.72, 0.8, 0.17}};
const std::vector<Whorl> star_lily = {{8, 0.95, 1.3, 1, 0.13}, {8, 0.7, 0.95, 0.98, 0.13}, {7, 0.46, 0.62, 0.88, 0.11}};
const std::vector<Whorl> lotus = {{6, 1.25, 1.5, 0.96, 0.3}, {5, 1.02, 1.02, 1, 0.33}, {5, 0.86, 0.5, 0.86, 0.3}};

void addLilyFlower(Brush& b, const V3& at, double r) {
  const bool is_star = b.form == "nouchali", is_cup = b.form == "lotus";
  const Colour& c = b.accent;
  const Colour fade = is_cup ? c.lerp(Colour("#fff6ea"), 0.62) : c.lerp(white, is_star ? 0.4 : 0.7);
  addFlower(b, at, r, is_cup || is_star ? c : fade, is_cup ? lotus : is_star ? star_lily : water_lily,
            {.tip = is_star ? 1.05 : 0.8, .cup = is_cup ? 0.42 : 0.3, .sepals = is_cup ? 0 : 4,
             .sepal = is_star ? 0.12 : 0.17, .stalk = 0.1, .petal = [&](SheetStyle& petal) {
               petal.narrow = is_cup ? 0.4 : 0.34;
               petal.paint = [&](double t, double, const Colour& tone) {
                 return tone.lerp(fade * 0.97, max(0.0, 0.9 - 1.25 * t));
               };
             }});
  if (is_cup) {
    // The flat-topped seed cone stands in the ring of stamens.
    b.sweep([&](double t) { return at + upward * (r * 0.3 * min(1.0, t * 1.2)); },
            [&](double t) { return r * (t > 0.84 ? 1.3 * (1 - t) + 0.004 : 0.07 + 0.15 * t); }, Colour("#d6c447"),
            {.rows = 6, .cols = 12, .tile = 1});
    for (int k = 0; k < 9; k++)
      b.bead(at + polar(k * golden, r * 0.052 * sqrt(double(k)), r * 0.302), r * 0.015, r * 0.012, Colour("#7d8a35"),
             {.rows = 2, .cols = 4});
  }
  addStamens(b, at + upward * (0.02 * r), upward, is_cup ? 58 : 46, r * (is_cup ? 0.36 : 0.44),
             r * (is_cup ? 0.32 : 0.5), gold,
             {.anther = is_star ? gold.lerp(c, 0.35) : Colour("#f8cf4a"), .spread = is_cup ? 1.05 : 0.92,
              .width = 0.026 * r, .inner = is_cup ? 0.24 : 0.12});
}

// A flower and a closed bud on tall stalks of their own.
void addLotusFlowers(Brush& b) {
  b.sweep([&](double t) { return polar(b.phase + 0.7, 0.03 + 0.03 * sin(PI * t), 0.8 * t); },
          [](double t) { return 0.012 - 0.003 * t; }, b.base, {.rows = 6, .cols = 7});
  addLilyFlower(b, polar(b.phase + 0.7, 0.03, 0.8), b.width * 0.72 * 1.02);
  const V3 bud = polar(b.phase + 3.4, 0.15, 0.62);
  b.stem(polar(b.phase + 3.4, 0.06), bud, 0.009, 0.007, b.base);
  for (int k = 0; k < 6; k++)
    addSheet(b, bud, b.phase + k * tau / 3 + (k > 2 ? 1 : 0), 0.155, 0.062, b.accent.lerp(b.base, k > 2 ? 0.4 : 0),
             {.from = 0.62, .to = -0.55, .tip = 0.9, .cup = 0.75, .tile = 2, .rows = 6});
}

void lilies(Brush& b) {
  const bool is_star = b.form == "nouchali", is_white = b.form == "whiteLotus", floats = b.form != "lotus";
  const double w = b.width;
  for (int i = 0; i < b.count; i++) {
    const double a = i * golden + b.phase, r = w * (0.78 + 0.29 * b.rng());
    const V3 centre = polar(a, sqrt(i + (floats ? 0.55 : 0)) * w * (is_star || is_white ? 1.17 : 1.34),
                            floats ? 0.012 + 0.012 * b.rng() : 0.29 + 0.43 * b.rng());
    const Colour tint = b.varied(b.base);
    if (!floats) {
      const V3 foot = polar(a, sqrt(double(i)) * w * 0.9);
      b.sweep([&](double t) { return foot.lerp(centre, t) + polar(a) * (-0.03 * sin(PI * t)); },
              [](double t) { return 0.0085 - 0.003 * t; }, b.base, {.rows = 6, .cols = 6});
    }
    // Radial veins meet above the stalk. The notch runs in to the same point.
    b.patch(b.close ? 16 : 9, is_white || b.close ? 72 : 48, 1, [&](double u, double t) -> Brush::Dot {
      const double theta = (floats ? tau - 0.3 : tau) * u + a + (floats ? 0.15 : 0);
      const double lip = floats ? 1 - 0.1 * square(max(0.0, 1 - 9 * min(u, 1 - u))) : 1;
      const double toothed = is_white ? 0.028 * sin(24 * theta) * pow(t, 8) : 0;
      V3 place =
          centre + polar(theta) * (r * (0.006 + 0.994 * t) * lip * (1 + 0.018 * sin(5 * theta) + toothed));
      place.y += r * (floats ? 0.016 * t * t * (1 + sin(3 * theta)) + 0.012 * t * sin(7 * theta)
                             : 0.27 * pow(t, 1.6) + (0.035 * sin(5 * theta) + 0.02 * sin(theta * 11)) * t * t);
      const double veins = pow(abs(cos(11 * (theta - a))), 14) * (1 - 0.6 * t);
      return {place, tint * (0.92 + 0.13 * t + 0.13 * veins)};
    }, !floats);
  }
  if (!floats) return addLotusFlowers(b);
  if (is_star)
    b.sweep([&](double t) { return polar(b.phase, 0.03 * t, 0.3 * t); },
            [&](double t) { return w * (0.05 - 0.02 * t); }, b.base.lerp(Colour("#7a5a3c"), 0.35),
            {.rows = 5, .cols = 7});
  addLilyFlower(b, is_star ? polar(b.phase, 0.03, 0.3) : upward * 0.05,
                w * 0.72 * (is_star ? 1.05 : is_white ? 1.2 : 1.02));
}

// Royal water lily: flat ribbed pads with a low upturned rim.
void victoria(Brush& b) {
  const Colour wall("#8d5a43"), pale("#a9b45c");
  const double span = b.width * 2.6;
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + i * tau / b.count, r = span * (0.76 + 0.24 * b.rng());
    const double reach = span * (1.76 + 0.25 * b.rng());
    const V3 centre = polar(a, reach, 0.012 * b.rng());
    const Colour tint = b.varied(b.base);
    b.patch(b.close ? 24 : 14, b.close ? 72 : 54, 1, [&](double u, double t) -> Brush::Dot {
      const double theta = tau * u + a, edge = clamp((t - 6.0 / 7) * 7), flat = clamp(t * 7 / 6);
      const double notch = 1 - 0.035 * pow(max(0.0, cos(theta - a)), 60);
      V3 place = centre + polar(theta) * (r * (0.004 + 0.996 * flat + 0.012 * edge) * notch);
      place.y += r * (0.012 * flat * flat + 0.095 * edge) + 0.02;
      // Thirteen main veins fork towards the rim in a paler green net.
      const double vein = pow(abs(cos(6.5 * (theta - a))), 24) * (1 - 0.5 * flat) +
                          0.4 * pow(abs(cos(13 * (theta - a) + 0.5)), 24) * flat;
      return {place, tint.lerp(pale, 0.45 * vein).lerp(wall, edge * 0.7) * (0.94 + 0.1 * flat)};
    }, true);
  }
  const V3 at = upward * 0.06;
  b.stem({}, at, 0.05, 0.045, b.base);
  addFlower(b, at, 0.86, b.accent,
            {{12, 1.25, 1.55, 1, 0.17}, {12, 0.86, 1.2, 0.98, 0.16}, {10, 0.5, 0.75, 0.92, 0.15},
             {8, 0.24, 0.26, 0.8, 0.13}},
            {.tip = 0.75, .sepals = 4, .sepal = 0.2, .calyx = Colour("#7c5145"), .stalk = 0.08});
  addStamens(b, at, upward, 40, 0.3, 0.36, Colour("#e8b04f"), {.anther = Colour("#c4577a"), .width = 0.022});
}

// --- Other floating and drowned plants --------------------------------------

// Two to four fronds bud from one another. The clusters drift together.
void duckweed(Brush& b) {
  for (int i = 0; i < b.count; i++) {
    V3 spot = polar(i * golden + b.phase, sqrt(i + b.rng() * 1.5) * b.width * 1.32);
    spot.x += 0.22 * b.random();
    spot.z += 0.22 * b.random();
    const int n = 2 + int(b.rng() * 2.6);
    const double facing = b.rng() * tau;
    for (int k = 0; k < n; k++) {
      const double d = facing + k * tau / max(3, n) + 0.3 * b.random();
      const double r = b.width * (0.98 - 0.13 * k) * (0.9 + 0.2 * b.rng());
      const V3 at = spot + polar(d) * (r * 0.86);
      const Colour tint = b.base.lerp(b.accent, 0.12 + 0.5 * b.rng());
      const double level = 0.04 * b.rng();
      b.patch(2, 12, 1, [&](double u, double t) -> Brush::Dot {
        const double q = u * tau;
        V3 place = at + polar(d) * (r * t * cos(q)) + polar(d + PI / 2) * (r * t * (0.7 + 0.07 * cos(q)) * sin(q));
        place.y = level + b.width * 0.16 * (1 - t * t);
        return {place, tint * (1.04 - 0.16 * t)};
      }, true);
    }
  }
}

// Six lobes open flat. The upper one carries the yellow eye.
void addHyacinthFlower(Brush& b, const V3& at, double d, double r) {
  const Colour lilac = b.accent.lerp(white, 0.22), violet("#6347bd"), eye("#f3cf35");
  const V3 axis = polar(d, 0.86, 0.5).normalized(), across = polar(d + PI / 2), high = across.cross(axis);
  for (int j = 0; j < 6; j++) {
    SheetStyle lobe{.axis = axis, .from = 0.6, .to = 1.5, .widest = 0.62, .narrow = 0.36, .tip = 0.6, .cup = 0.16,
                    .tile = 2, .cols = 2, .rows = 5, .light = {0.92, 1.05}};
    if (j)
      lobe.paint = [&](double t, double x, const Colour& c) {
        return c.lerp(violet, 0.35 * (1 - t) * (abs(x) < 0.4 ? 1 : 0));
      };
    else
      lobe.paint = [&](double t, double x, const Colour& c) {
        return abs(x) < 0.2 && t > 0.3 && t < 0.7 ? eye : c.lerp(violet, t < 0.85 ? 0.62 - 0.4 * abs(x) : 0);
      };
    addSheet(b, at, high * cos(j * tau / 6) + across * sin(j * tau / 6), r, r * (j ? 0.29 : 0.38), lilac, lobe);
  }
}

void hyacinth(Brush& b) {
  const Colour pale = b.base.lerp(Colour("#a9bf5d"), 0.45);
  for (int i = 0; i < b.count; i++) {
    const double q = (i + 0.5) / b.count, a = b.phase + i * golden;
    const double reach = 0.16 + 0.27 * q, rise = 0.5 - 0.26 * q + 0.05 * b.random(), bulb = 0.045 + 0.022 * q;
    // The petiole swells into a smooth float just above the water.
    const auto path = [&](double t) { return polar(a, 0.05 + reach * pow(t, 0.8), 0.02 + rise * pow(t, 1.2)); };
    b.sweep(path, [&](double t) { return 0.015 + bulb * pow(max(0.0, 1 - square((t - 0.27) / 0.29)), 0.75); }, pale,
            {.rows = 12, .cols = 9, .tile = 1, .paint = [&](double t, double, const Colour& c, const V3&) {
               return c.lerp(b.base, clamp(t * 1.6 - 0.5)) * (0.86 + 0.18 * t);
             }});
    addSheet(b, path(1), a + 0.35 * b.random(), 0.25, 0.158, b.base,
             {.from = 0.5 + 0.7 * q, .to = 0.75 + 0.7 * q, .widest = 0.5, .narrow = 0.5, .tip = 0.5, .cup = 0.34,
              .back = 0.12, .cols = 6, .rows = 9, .light = {0.9, 1.1}});
  }
  for (int s = 0; s < 2; s++) {
    const double a = b.phase + 2.2 + s * 2.6, h = s ? 0.72 : 0.93;
    const auto path = [&](double t) { return polar(a, 0.03 + (s ? 0.17 : 0.05) * t, h * t); };
    b.sweep(path, [](double t) { return 0.018 - 0.008 * t; }, b.base, {.rows = 7, .cols = 7});
    const int n = s ? 8 : 13;
    for (int k = 0; k < n; k++) {
      const double t = double(k) / n, d = a + k * golden;
      addHyacinthFlower(b, path(1 - 0.36 * t) + polar(d) * 0.026, d,
                        0.115 * (0.72 + 0.35 * sin(PI * min(1.0, t + 0.2))));
    }
  }
}

// Whorls of stiff forked threads crowd together towards the growing tip.
void hornwort(Brush& b) {
  constexpr int whorls = 32;
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + i * golden, l = 0.62 + 0.38 * b.rng();
    const V3 foot = polar(a, 0.26 * sqrt(double(i) / b.count));
    const auto path = [&](double t) {
      return foot + upward * (l * t) + polar(a) * (0.24 * t * t) + polar(b.phase) * (0.05 * sin(t * 6 + i) * t);
    };
    b.sweep(path, [](double t) { return 0.0052 * (1 - 0.6 * t); }, b.base.lerp(Colour("#8a7a4a"), 0.3),
            {.rows = 14, .cols = 5});
    for (int j = 0; j < whorls; j++) {
      const double t = 1 - pow(1 - (j + 1.0) / whorls, 1.28);
      const V3 at = path(t);
      const double size = 0.088 * (0.8 + 0.3 * sin(PI * t)) * (1 - 0.62 * pow(t, 8)) * (0.68 + 0.3 * l);
      const Colour tint = b.base.lerp(b.accent, 0.15 + 0.7 * t * t);
      for (int k = 0; k < 9; k++) {
        const double d = a + j * 0.35 + k * tau / 9 + 0.1 * b.random();
        const double lift = 0.35 + 1.1 * pow(t, 6) + 0.12 * b.random();
        const V3 fork = at + polar(d, 0.52, 0.52 * lift * 0.7) * size;
        addHair(b, [&](double s) { return at.lerp(fork, s); }, 0.0042, tint, {.rows = 1, .tilt = 0.8, .taper = 0.3});
        for (const int s : {-1, 1}) {
          const V3 end = fork + polar(d + s * 0.36, 0.55, 0.55 * lift) * size;
          addHair(b, [&](double q) { return fork.lerp(end, q); }, 0.0036, tint * 1.08,
                  {.rows = 1, .tilt = 0.8, .taper = 0.7});
        }
      }
    }
  }
}

// --- Plants that stand in the water -----------------------------------------

// A velvety brown cylinder with the thin straw-coloured male spike above, and long leaves from the foot.
void dressCattail(Brush& b, const Brush::Path& path, const V3& foot, double a) {
  const double from = 0.76 + 0.03 * b.random();
  b.sweep([&](double t) { return path(from + 0.13 * t); },
          [](double t) { return 0.0145 * pow(min(1.0, sin(PI * (0.03 + 0.94 * t)) * 5), 0.6); }, b.accent,
          {.rows = 10, .cols = b.close ? 16 : 12, .tile = 2, .paint = [](double t, double, const Colour& c, const V3&) {
             return c * (0.94 + 0.12 * t);
           }});
  b.sweep([&](double t) { return path(from + 0.13 + 0.11 * t); },
          [](double t) { return 0.0056 * (1 - 0.8 * t * t * t); }, Colour("#b59a5d"),
          {.rows = 4, .cols = 6, .tile = 2});
  for (int j = 0; j < 5; j++) {
    const double length = 0.72 + 0.3 * b.rng();
    addSheet(b, foot, a + j * golden, length, 0.0135, b.base,
             {.from = 0.06 + 0.07 * b.rng(), .to = 0.18 + 0.4 * b.rng() + (j == 4 ? 0.5 : 0), .widest = 0.35,
              .narrow = 0.75, .tip = 0.95, .cup = 0, .fold = 0.3, .twist = 1.6 * b.random(), .cols = 2, .rows = 7});
  }
}

// Small ovoid spikelets on uneven rays sit just below a short green bract.
void addSpikelets(Brush& b, const V3& node, double a) {
  for (int k = 0; k < 7; k++) {
    const double d = a + k * golden, reach = k < 3 ? 0.012 : 0.022 + 0.034 * b.rng();
    const V3 end = node + polar(d, reach, 0.012 + 0.75 * reach - (k > 4 ? 0.03 : 0));
    if (k > 2)
      addHair(b, [&](double t) { return node.lerp(end, t) + upward * (0.012 * sin(PI * t)); }, 0.0026, b.base,
              {.taper = 0.2});
    b.bead(end, 0.0062, 0.0145, b.varied(b.accent, 0.5),
           {.axis = polar(d, 0.8, k > 4 ? 0.1 : 1).normalized(), .rows = 3, .cols = 5,
            .shape = [](double z, double) { return 1 - 0.25 * z; }});
  }
}

void reeds(Brush& b) {
  const bool is_cattail = b.form == "cattail";
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + i * golden, l = 0.7 + 0.3 * b.rng();
    const V3 foot = polar(a, sqrt(double(i) / b.count) * (is_cattail ? 0.2 : 0.17));
    const auto path = [&](double t) {
      return foot + upward * (l * t) + polar(a) * ((is_cattail ? 0.06 : 0.17) * t * t);
    };
    b.sweep(path, [&](double t) { return b.width * (0.72 - 0.42 * t); }, b.base,
            {.rows = is_cattail ? 9 : 7, .cols = 6});
    if (is_cattail) dressCattail(b, path, foot, a);
    else addSpikelets(b, path(0.94), a);
  }
}

void duckPotato(Brush& b) {
  const Colour maroon("#7a1f3c");
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + i * golden, q = (i + 0.5) / b.count;
    const double h = 0.5 + 0.2 * b.rng() - 0.18 * q, lean = 0.1 + 0.27 * q;
    const V3 foot = polar(a, 0.08 * sqrt(q));
    const auto path = [&](double t) { return foot + upward * (h * t) + polar(a) * (lean * pow(t, 1.7)); };
    b.sweep(path, [](double t) { return 0.014 - 0.007 * t; }, b.base, {.rows = 7, .cols = 6, .tile = 1});
    // Two long pointed lobes run back past the stalk of the arrowhead.
    addSheet(b, path(1), a + 0.3 * b.random(), 0.27, 0.082, b.base,
             {.from = 0.45 + 0.6 * q, .to = 0.85 + 0.7 * q, .widest = 0.16, .narrow = 0.92, .tip = 1.15, .cup = 0.1,
              .fold = 0.12, .back = 0.95, .corner = 0.95, .cols = 8, .rows = 11});
  }
  const auto dress = [&](SheetStyle& petal) {
    petal.widest = 0.66;
    petal.rows = 7;
    petal.paint = [&](double t, double x, const Colour& c) {
      return c.lerp(maroon, t > 0.1 && t < 0.42 && abs(x) < 0.8 ? 0.85 : 0);
    };
  };
  for (int s = 0; s < 3; s++) {
    const double a = b.phase + 1.1 + s * 2.1, h = 0.93 - 0.13 * s;
    const auto path = [&](double t) { return polar(a, 0.03 + (0.06 + 0.07 * s) * t * t, h * t); };
    b.sweep(path, [](double t) { return 0.012 - 0.006 * t; }, b.base, {.rows = 7, .cols = 6});
    for (int k = 0; k < 9; k++) {
      const int tier = k / 3;
      const double d = a + k * tau / 3 + tier * 0.6;
      const V3 node = path(1 - 0.09 * tier), axis = polar(d, 0.8, 0.62).normalized();
      const V3 end = node + polar(d, 0.052 + 0.012 * tier, 0.042);
      b.stem(node, end, 0.0034, 0.003, b.base, {.cols = 4});
      addFlower(b, end, 0.058, b.accent, {{3, 0.75, 1.5, 1, 0.56}},
                {.axis = axis, .tip = 0.5, .cup = 0.12, .stalk = 0.2, .petal = dress});
      addStamens(b, end, axis, 14, 0.018, 0.02, gold, {.width = 0.0022});
    }
  }
}

void waterPoppies(Brush& b) {
  const auto dress = [](SheetStyle& petal) {
    petal.widest = 0.66;
    petal.cols = 6;
    petal.rows = 9;
    petal.paint = [heart = Colour("#f2b92a")](double t, double, const Colour& c) {
      return c.lerp(heart, max(0.0, 0.8 - 1.7 * t));
    };
  };
  for (int i = 0; i < b.count * 2; i++) {
    const double d = b.phase + i * golden;
    const double reach = 0.14 + 0.34 * sqrt(double(i) / b.count / 2) * (1.7 + 0.25 * b.random());
    const V3 at = polar(d, reach, 0.006 + 0.012 * b.rng());
    const double heading = d + 0.9 * b.random(), size = 0.115 + 0.045 * b.rng();
    const Colour green = b.base.lerp(Colour("#83ae35"), 0.2 + 0.3 * b.rng()), tint = b.varied(green);
    b.sweep([&](double t) { return polar(d - 0.25 * (1 - t), at.length() * t, 0.005 + (at.y - 0.005) * t); }, 0.0028,
            b.base, {.rows = 4, .cols = 4});
    b.patch(b.close ? 10 : 7, b.close ? 44 : 32, 1, [&](double u, double t) -> Brush::Dot {
      const double a = tau * u, r = size * t * (1 - 0.28 * pow(max(0.0, -cos(a)), 9));
      V3 place = at + polar(heading) * (r * cos(a) * 1.12) + polar(heading + PI / 2) * (r * 0.94 * sin(a));
      place.y += size * (0.07 * t * (1 - t) + 0.018 * t * sin(3 * a + i));
      return {place, tint * (0.88 + 0.2 * t + 0.05 * pow(max(0.0, cos(7 * a)), 6))};
    }, true);
    if (i % 5) continue;
    const V3 top = at + polar(d + 1.2, 0.07, 0.19 + 0.05 * b.rng()), axis = polar(d + 1.2, 0.28, 1).normalized();
    b.sweep([&](double t) { return at.lerp(top, t) + polar(d) * (0.02 * sin(PI * t)); }, 0.0068, b.base,
            {.rows = 4, .cols = 5});
    addFlower(b, top, 0.155, b.accent, {{3, 0.8, 1.35, 1, 0.62}},
              {.axis = axis, .tip = 0.5, .cup = 0.22, .sepals = 3, .stalk = 0.09, .petal = dress});
    addStamens(b, top, axis, 26, 0.036, 0.048, Colour("#74304a"), {.anther = Colour("#5b2338"), .width = 0.0034});
  }
}

// A spray that zigzags as it hangs. Each angle holds a pair of bracts.
void addThaliaSpray(Brush& b, const V3& from, double d) {
  const Colour bract = b.accent.lerp(Colour("#d9c8d8"), 0.4), violet = b.accent.lerp(Colour("#6a35a5"), 0.5);
  const double reach = 0.1 + 0.05 * b.rng(), drop = 0.12 + 0.08 * b.rng();
  const auto spray = [&](double t) {
    return from + polar(d) * (reach * sin(min(1.0, t * 1.25) * 1.45)) +
           upward * (0.06 * sin(PI * t * 0.8) - drop * t * t);
  };
  addHair(b, spray, 0.0035, b.base, {.rows = 6, .taper = 0.4});
  for (int j = 0; j < 7; j++) {
    const V3 at = spray(0.36 + 0.64 * (j / 6.0));
    const double side = d + (j % 2 ? 1 : -1) * 1.1;
    for (const double turned : {0.35, -0.35})
      addSheet(b, at, side + turned, 0.024, 0.0066, bract,
               {.from = 1.5, .to = 2.2, .tip = 1, .cup = 0.6, .tile = 2, .cols = 2, .rows = 3});
    if (j % 2 == 0)
      addFloret(b, at + polar(side, 0.012, -0.004), polar(side, 1, 0.1).normalized(), 0.0125, violet,
                {.points = 4, .cup = 0.7, .heart = Colour("#f0e2ff")});
  }
}

void thalia(Brush& b) {
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + i * golden, q = (i + 0.5) / b.count, h = 0.34 + 0.2 * b.rng() - 0.08 * q;
    const V3 foot = polar(a, 0.09 * sqrt(q));
    const auto path = [&](double t) { return foot + upward * (h * t) + polar(a) * ((0.05 + 0.14 * q) * t * t); };
    b.sweep(path, [](double t) { return 0.0095 - 0.004 * t; }, b.base, {.rows = 6, .cols = 6, .tile = 1});
    const double facing = a + 0.25 * b.random(), length = 0.3 + 0.05 * b.rng();
    addSheet(b, path(1), facing, length, 0.072, b.base,
             {.from = 0.12 + 0.5 * q, .to = 0.42 + 0.7 * q, .widest = 0.32, .narrow = 0.5, .tip = 0.95, .cup = 0.14,
              .fold = 0.1, .cols = 6, .rows = 10});
  }
  for (int s = 0; s < 3; s++) {
    const double a = b.phase + 0.6 + s * 2.2, h = 0.93 - 0.08 * s;
    const auto path = [&](double t) { return polar(a, 0.03 + 0.07 * (s + 0.4) * t * t, h * t); };
    b.sweep(path, [](double t) { return 0.0066 - 0.003 * t; }, b.base, {.rows = 8, .cols = 5});
    for (int k = 0; k < 9; k++) addThaliaSpray(b, path(1 - 0.021 * k), a + k * golden);
  }
}

}  // namespace

Form pondForm(const Row& nature) {
  const std::string_view f = nature.text("form");
  if (isOneOf(f, {"lily", "lotus", "nouchali", "whiteLotus"})) return lilies;
  if (f == "duckweed") return duckweed;
  if (f == "hyacinth") return hyacinth;
  if (f == "hornwort") return hornwort;
  if (f == "cattail" || f == "bulrush") return reeds;
  if (f == "victoria") return victoria;
  if (f == "sagittaria") return duckPotato;
  if (f == "hydrocleys") return waterPoppies;
  return f == "thalia" ? thalia : nullptr;
}

}  // namespace treegen
