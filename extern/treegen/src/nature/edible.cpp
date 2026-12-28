// Berries and the herbs of the kitchen. Ported from nature/edible.js.
#include "nature/forms.hpp"
#include "nature/parts.hpp"

namespace treegen {

using std::abs, std::cos, std::max, std::min, std::pow, std::sin, std::sqrt;

namespace {

const Colour white("#fffaf0");

// --- Berries ----------------------------------------------------------------

// Built around its attachment point. `dir` is -1 when it hangs.
void addFruit(Brush& b, const V3& at, double r, int dir = -1) {
  const std::string_view f = b.form;
  const Colour c = b.accent.lerp(Colour(f == "blackberry" ? "#b52b38" : "#d3cf7a"), pow(b.rng(), 5) * 0.75);
  const auto addCalyx = [&](int n, double size, double width, double bend) {
    for (int j = 0; j < n; j++)
      addSheet(b, at, j * tau / n + b.phase, size * r, width * r, b.base,
               {.axis = upward * -dir, .from = 1.5, .to = 1.5 + bend, .tip = 1, .cols = 2, .rows = 3});
  };
  if (f == "cloudberry") {
    // A few plump translucent drupelets, each lit towards its top.
    const V3 centre = at + upward * (0.55 * r);
    b.bead(centre, 0.62 * r, 0.6 * r, c * 0.85, {.rows = 4, .cols = 7, .tile = 2});
    for (int j = 0; j < 17; j++) {
      const double y = 1 - 1.62 * (j + 0.4) / 17;
      b.bead(centre + polar(j * golden, sqrt(1 - y * y), y) * (0.58 * r), 0.37 * r, 0.37 * r, b.varied(c, 0.3),
             {.rows = 4, .cols = 6, .tile = 2,
              .paint = [glow = Colour("#ffe3a0")](double t, double, const Colour& k, const V3&) {
                return (k * (0.82 + 0.3 * t)).lerp(glow, 0.3 * t * t);
              }});
    }
    return addCalyx(5, 1.2, 0.26, 0.5);
  }
  const bool is_strawberry = f == "woodberry", is_compound = f == "raspberry" || f == "blackberry";
  const double h = r * (is_strawberry ? 1.25 : f == "blackberry" ? 1.2 : 1.04);
  const V3 centre = at + upward * (h * dir * 0.94);
  if (is_compound) {
    // Every second sample rises and the others sink, so one closed surface reads as drupelets.
    constexpr int rows = 6, cols = 10;
    const auto is_high = [](double t, double a) {
      return std::fmod(rounded(t * rows) + rounded(a / tau * cols), 2) == 0;
    };
    b.bead(centre, r, h, c,
           {.rows = rows, .cols = cols, .tile = 2,
            .shape = [&](double z, double a) {
              return (0.93 + 0.1 * z) * (is_high(std::asin(clamp(z, -1, 1)) / PI + 0.5, a) ? 1.09 : 0.88);
            },
            .paint = [&](double t, double a, const Colour& k, const V3&) {
              return b.varied(k, 0.2) * (is_high(t, a) ? 1.12 : 0.62);
            }});
    addCalyx(5, 1.25, 0.24, 0.3);
  } else if (is_strawberry) {
    b.bead(centre, r, h, c,
           {.rows = 7, .cols = 11, .tile = 2, .shape = [](double z, double) { return 0.9 + 0.36 * z; },
            .paint = [](double t, double, const Colour& k, const V3&) { return k * (0.86 + 0.24 * t); }});
    const Colour seed("#f2c96c");
    for (int j = 0; j < 26; j++) {
      const double y = 1 - 2 * (j + 0.7) / 27;
      b.bead(centre + polar(j * golden) * (r * sqrt(1 - y * y) * (0.92 + 0.36 * y)) + upward * (h * y), 0.055 * r,
             0.085 * r, seed, {.rows = 2, .cols = 4});
    }
    addCalyx(8, 0.95, 0.22, 0.35);
  } else {
    const bool is_striped = f == "gooseberry";
    b.bead(centre, r, h, c,
           {.rows = is_striped ? 6 : 5, .cols = is_striped ? 16 : 7, .tile = 2,
            // Veins glow through the pale skin of a gooseberry.
            .paint = [=](double t, double a, const Colour& k, const V3&) {
              if (!is_striped) return k * (0.75 + 0.4 * t);
              return (k * (0.86 + 0.22 * t)).lerp(white, cos(a * 8) > 0.5 ? 0.28 : 0);
            }});
    b.bead(centre + upward * (-h * 1.03), r * 0.2, r * 0.2, Colour("#6b4a35"), {.rows = 2, .cols = 5, .tile = 0});
  }
}

// Wild strawberries and cloudberries stay low, with every flowering stalk on its own.
void lowBerries(Brush& b) {
  const bool is_cloudberry = b.form == "cloudberry";
  const Colour green = b.base.lerp(Colour("#9a7a4a"), 0.25);
  const int leaves = b.count * (is_cloudberry ? 1 : 2);
  for (int i = 0; i < leaves; i++) {
    const double a = b.phase + i * golden, q = sqrt((i + 0.3) / leaves), reach = (is_cloudberry ? 0.72 : 0.55) * q;
    const double h = (is_cloudberry ? 0.52 : 0.58) * (1 - 0.35 * q) * (0.82 + 0.3 * b.rng());
    const auto path = [&](double t) {
      return polar(a, reach * 0.5) + upward * (h * t) + polar(a) * (reach * 0.6 * t * t);
    };
    b.sweep(path, [&](double t) { return (is_cloudberry ? 0.014 : 0.011) * (1 - 0.35 * t); }, green,
            {.rows = 4, .cols = 5});
    if (!is_cloudberry) {
      addCompound(b, path(1), a + 0.5 * b.random(), 0.225, 1, b.base,
                  {.rise = 1.25, .is_palmate = true, .tip = 0.6, .tooth = 0.24});
      continue;
    }
    for (int k = 0; k < 2; k++) {
      const V3 root = path(k ? 1 : 0.55);
      const double d = a + (k ? 0 : 2.3);
      const V3 end = root + polar(d, 0.12, 0.08);
      b.stem(root, end, 0.011, 0.009, green);
      addFan(b, end, d, 0.25 * (k ? 1 : 0.85), b.base,
             {.depth = 0.2, .tooth = 0.07, .tilt = 1.3 + 0.2 * b.random(), .droop = 0.22, .pleat = 0.09, .rows = 4,
              .basal = 0.8, .round = 0.8, .seg = 6});
    }
  }
  // The fruit nods, or is held up.
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + 1.1 + i * golden, r = (is_cloudberry ? 0.5 : 0.62) * sqrt((i + 0.4) / b.count);
    const V3 top = polar(a, r + 0.06, is_cloudberry ? 0.8 + 0.14 * b.rng() : 0.42 + 0.34 * b.rng());
    const V3 foot = polar(a, r * 0.7);
    b.sweep([&](double t) { return foot.lerp(top, t) + polar(a) * (0.05 * sin(PI * t)); }, 0.0095, green,
            {.rows = 5, .cols = 5});
    if (i % 4 == 1) {
      addFlower(b, top, 0.105, white, {{5, 1.05, 1.4, 1, 0.42}},
                {.axis = polar(a, 0.3, 1).normalized(), .tip = 0.5, .sepals = 5, .stalk = 0.2});
      addStamens(b, top, upward, 18, 0.034, 0.03, Colour("#efc33c"), {.width = 0.004});
    } else if (is_cloudberry) {
      addFruit(b, top, 0.105, 1);
    } else {
      for (int k = 0; k < 2; k++) {
        const V3 tip = top + polar(a + k * 2.6, 0.09, -0.03 - 0.08 * k);
        addHairBetween(b, top, tip, 0.009, green, {.taper = 0.2}, 0.05);
        addFruit(b, tip, 0.056 * (k ? 0.8 : 1));
      }
    }
  }
}

void cranberries(Brush& b) {
  const Colour wood("#8a5138"), stalk("#a4543f");
  for (int i = 0; i < b.count * 2; i++) {
    const double a = b.phase + i * golden, reach = 1.3 + 0.55 * b.rng();
    const auto path = [&](double t) {
      return polar(a + 0.45 * sin(3 * t + i), 0.05 + reach * t, 0.04 + 0.05 * square(sin(6 * t + i)));
    };
    b.sweep(path, 0.012, wood, {.rows = 7, .cols = 4});
    // Short leafy uprights rise from the runners and make the mat.
    for (int k = 0; k < 6; k++) {
      const V3 root = path(0.12 + 0.15 * k), lean = polar(a + k * golden, 0.15);
      const double h = 0.2 + 0.17 * b.rng();
      const auto shoot = [&](double t) { return root + upward * (h * t) + lean * (t * t); };
      addHair(b, shoot, 0.012, b.base.lerp(wood, 0.4), {.taper = 0.3});
      for (int j = 0; j < 10; j++) {
        const double t = 0.12 + 0.88 * j / 9;
        addSheet(b, shoot(t), i + j * golden, 0.115, 0.027, b.base.lerp(b.accent, j > 7 ? 0.12 : 0),
                 {.from = 1.05 - 0.5 * pow(t, 6), .to = 1.5, .widest = 0.5, .narrow = 0.5, .tip = 0.55, .cols = 2,
                  .rows = 3});
      }
      if ((i + k) % 5 > 2) continue;
      // Fruit hangs clear of the mat on a thin arching stalk.
      const double away = 0.1 + 0.04 * b.rng(), rise = 0.02 - 0.05 * b.rng();
      const V3 at = shoot(0.9) + polar(a + k * golden, away, rise);
      addHairBetween(b, shoot(0.6), at, 0.007, stalk, {}, 0.05);
      addFruit(b, at, 0.052);
    }
  }
}

// Fruit ripens in a loose group at the end of short prickly stalks.
void addTruss(Brush& b, const V3& from, double d) {
  const bool is_bramble = b.form == "blackberry";
  const V3 end = from + polar(d, 0.11, is_bramble ? 0.05 : -0.01);
  addHairBetween(b, from, end, 0.0045, b.base, {.rows = 3, .taper = 0.3}, 0.03);
  for (int k = 0; k < (is_bramble ? 5 : 4); k++) {
    const V3 node = end + polar(d + k * golden, k ? 0.032 : 0.008, -0.012 - 0.014 * k);
    addHairBetween(b, end, node, 0.003, b.base, {.taper = 0.1}, 0.014);
    if (k == 3 && b.rng() < 0.6) {
      const V3 axis = polar(d, 0.7, 0.7);
      addFlower(b, node, 0.024, white, {{5, 1.1, 1.5, 1, 0.34}},
                {.axis = axis, .tip = 0.55, .petal = [](SheetStyle& petal) { petal.rows = 4, petal.cols = 2; }});
      addStamens(b, node, axis, 10, 0.009, 0.009, Colour("#c9b765"), {.width = 0.0012});
    } else {
      addFruit(b, node, is_bramble ? 0.0165 : 0.0145);
    }
  }
}

// Canes of blackberries and raspberries.
void addCane(Brush& b, int i, const Brush::Path& path, double a, const Colour& wood) {
  const bool is_bramble = b.form == "blackberry";
  const Colour pale = b.base.lerp(white, 0.45), thorn = wood.lerp(Colour("#c98a6a"), 0.5);
  const int nodes = is_bramble ? 15 : 11, thorns = is_bramble ? 26 : 12;
  for (int j = 0; j < nodes; j++) {
    const double t = (is_bramble ? 0.07 : 0.2) + (is_bramble ? 0.95 : 0.79) * (j + 0.5) / nodes, d = a + j * golden;
    const double size = (is_bramble ? 0.135 : 0.098) * (0.8 + 0.35 * b.rng()) * (1 - 0.25 * pow(t, 4));
    const int pairs = (is_bramble ? j % 5 == 1 : j % 3 == 0) ? 2 : 1;
    addCompound(b, path(t), d, size, pairs, b.varied(b.base, 0.35),
                {.rise = 0.65, .apart = is_bramble ? 0.34 : 0, .is_palmate = is_bramble,
                 .wide = is_bramble ? 0.31 : 0.33, .pale = pale, .rows = is_bramble ? 7 : 8,
                 .cols = is_bramble ? 2 : 4});
    if (is_bramble ? t > 0.5 && j % 3 == i % 3 : t > 0.45 && j % 2) addTruss(b, path(t), d + 1.9);
  }
  for (int j = 0; j < thorns; j++) {
    const V3 at = path((j + 0.6) / thorns), d = polar(j * golden, 1, -0.45);
    addHair(b, [&](double t) { return at + d * ((is_bramble ? 0.022 : 0.013) * t); }, 0.0075, thorn,
            {.rows = 1, .taper = 0.95});
  }
}

void addLobedLeaf(Brush& b, const V3& at, double d) {
  const bool is_goose = b.form == "gooseberry";
  const double r = (is_goose ? 0.06 : 0.086) * (0.75 + 0.4 * b.rng());
  const V3 end = at + polar(d, 0.62, 0.4) * r;
  addHairBetween(b, at, end, 0.0036, b.base, {.rows = 1, .taper = 0.1});
  addFan(b, end, d, r, b.base,
         {.lobes = is_goose ? 3 : 5, .depth = is_goose ? 0.4 : 0.3, .teeth = 1, .tooth = 0.05,
          .tilt = 1.72 + 0.34 * b.random(), .droop = 0.16, .pleat = 0.06, .rows = 3, .basal = 0.68,
          .round = is_goose ? 0.6 : 0.95, .seg = is_goose ? 4 : 6});
}

// Side shoots of currants and gooseberries.
void addTwigs(Brush& b, int i, const Brush::Path& path, double a, const Colour& wood) {
  const bool is_goose = b.form == "gooseberry", is_red = b.form == "redcurrant";
  const int shoots = is_goose ? 4 : 3;
  const Colour thorn("#c9b28d");
  for (int j = 0; j < shoots; j++) {
    const V3 root = path(0.3 + 0.62 * j / shoots);
    const double d = a + j * golden + 0.5;
    const V3 tip = root + polar(d, 0.15, 0.14 + 0.05 * b.rng());
    b.stem(root, tip, 0.0055, 0.003, wood);
    for (int k = 0; k < 3; k++) addLobedLeaf(b, root.lerp(tip, 0.35 + 0.32 * k), d + k * golden);
    if (is_goose) {
      for (int k = 0; k < 3; k++) {
        const V3 at = root.lerp(tip, 0.2 + 0.3 * k), out = polar(d + 2 + k, 0.8, 0.5);
        addHair(b, [&](double t) { return at + out * (0.028 * t); }, 0.0055, thorn, {.rows = 1, .taper = 0.95});
      }
      for (int k = 0; (i + j) % 2 == 0 && k < 1 + j % 2; k++) {
        const V3 from = root.lerp(tip, 0.45 + 0.3 * k), at = from + polar(d + 1.2, 0.012, -0.026);
        addHairBetween(b, from, at, 0.003, b.base, {.rows = 1, .taper = 0});
        addFruit(b, at, 0.0195);
      }
      continue;
    }
    if (is_red ? j == 2 && i % 2 : (i + j) % 2) continue;
    // A string of berries hangs below the leaves, the largest nearest to the twig.
    const int many = is_red ? 8 : 6;
    const V3 from = root.lerp(tip, 0.3), out = polar(d + 1.5, 0.05);
    const auto string = [&](double t) {
      return from + out * sin(1.5 * t) + upward * (0.012 * sin(PI * t) - 0.15 * t * t);
    };
    addHair(b, string, 0.003, b.base.lerp(b.accent, 0.2), {.rows = 4, .taper = 0.3});
    for (int k = 0; k < many; k++)
      addFruit(b, string(0.3 + 0.7 * k / (many - 1)) + polar(k * golden, 0.0135, -0.002),
               (is_red ? 0.0125 : 0.0145) * (1 - 0.045 * k));
  }
  addLobedLeaf(b, path(1), a);
  addLobedLeaf(b, path(0.97), a + 2.4);
  addLobedLeaf(b, path(0.93), a + 4.4);
}

void berries(Brush& b) {
  const std::string_view f = b.form;
  if (f == "woodberry" || f == "cloudberry") return lowBerries(b);
  if (f == "cranberry") return cranberries(b);
  const bool is_bramble = f == "blackberry", is_raspberry = f == "raspberry", is_cane = is_bramble || is_raspberry;
  const Colour wood = is_cane ? b.base.lerp(Colour(is_bramble ? "#7b3a3f" : "#a5784f"), 0.65)
                              : Colour(f == "gooseberry" ? "#8a7560" : "#7a6350");
  const double girth = is_bramble ? 0.0092 : is_cane ? 0.0088 : f == "gooseberry" ? 0.0072 : 0.0082;
  const int shoots = is_bramble ? b.count + 4 : b.count;
  for (int i = 0; i < shoots; i++) {
    const double a = b.phase + i * golden, q = sqrt((i + 0.2) / shoots);
    const double h = (is_cane ? 0.84 : 0.8) * (1 - 0.22 * q) + 0.14 * b.rng();
    const Brush::Path path = [&](double t) {
      // Long canes rise, arch over and run back down towards the ground.
      if (is_bramble)
        return polar(a + 0.35 * sin(2 * t + i), 0.05 + (0.55 + 0.5 * q) * t,
                     0.02 + h * 1.12 * sin(min(PI, 0.12 + t * (1.75 + 0.6 * q))) - 0.1);
      if (is_raspberry) return polar(a, 0.13 * q + 0.27 * q * t * t, h * t - 0.1 * q * pow(t, 4));
      return polar(a + 0.12 * sin(4 * t + i), 0.04 + 0.5 * q * pow(t, 1.25), h * t * (1 - 0.13 * q * t));
    };
    b.sweep(path, [&](double t) { return girth * (1 - 0.66 * t); }, wood, {.rows = b.close ? 17 : 11, .cols = 6});
    if (is_cane) addCane(b, i, path, a, wood);
    else addTwigs(b, i, path, a, wood);
  }
}

// --- Kitchen ----------------------------------------------------------------

struct UmbelStyle {
  int rays, each;
  double size, head;
  Colour colour, heart;
};
// Spokes with small open flowers. The outer rays curve up to one level dome.
void addUmbel(Brush& b, const V3& at, double r, const UmbelStyle& style) {
  const auto& [rays, each, size, head, colour, heart] = style;
  for (int k = 0; k < rays; k++) {
    const double q = sqrt((k + 0.4) / rays);
    const V3 out = polar(k * golden, q), tip = at + out * r + upward * (r * (0.72 - 0.24 * q * q));
    addHair(b, [&](double t) { return at.lerp(tip, t) + out * (r * 0.12 * sin(PI * t)); }, r * 0.017, b.base,
            {.tilt = double(k), .taper = 0.3});
    for (int j = 0; j < each; j++) {
      const double s = r * head * sqrt((j + 0.2) / each), away = sqrt(double(j) / each);
      addSpeck(b, tip + polar(j * golden, s, r * 0.05 - s * 0.16), polar(j * golden, 0.4 * away, 1).normalized(),
               r * size * (size > 0.05 ? 0.75 + 0.45 * away : 1), b.varied(colour, 0.3),
               {.angle = double(j), .heart = heart});
    }
  }
}

// Leaves as fine as hair divide twice along a soft arching axis.
void addPlume(Brush& b, const V3& from, double dir, double length, const Colour& tint) {
  const auto axis = [&](double t) {
    return from + polar(dir) * (length * (0.92 * t - 0.12 * t * t)) + upward * (length * (0.72 * t - 0.6 * t * t));
  };
  addHair(b, axis, 0.0042, tint, {.rows = 3, .taper = 0.6});
  for (int k = 0; k < 8; k++)
    for (const int side : {-1, 1}) {
      const double t = 0.24 + 0.095 * k, d = dir + side * (1.15 - 0.5 * t);
      const double l = length * 0.46 * sin(PI * (0.12 + 0.8 * t));
      const V3 node = axis(t), end = node + polar(d, 1, 0.22 + 0.25 * b.random()) * l;
      addHairBetween(b, node, end, 0.0028, tint, {.rows = 1, .taper = 0.4, .tile = 1});
      for (int j = 0; j < 6; j++) {
        const double s = 0.3 + 0.13 * j;
        const V3 root = node.lerp(end, s), e = polar(d + (j % 2 ? 1 : -1) * 0.75, 1, 0.5 * b.random());
        addHair(b, [&](double v) { return root + e * (l * 0.42 * (1.15 - s) * v); }, 0.0027, tint * 1.1,
                {.rows = 1, .tilt = b.rng(), .taper = 0.5, .tile = 1});
      }
    }
}

// Wedge leaflets with three notched lobes, set in threes on branched stalks.
void addSpray(Brush& b, const V3& from, double d, double size) {
  const bool is_coriander = b.form == "coriander";
  for (int k = -1; k <= 1; k++) {
    const double e = d + k * 1.05;
    const V3 node = from + polar(e, k ? 0.62 : 1.05, 0.28) * size;
    addHairBetween(b, from, node, 0.0045, b.base, {.rows = 1, .taper = 0.3});
    for (int j = -1; j <= 1; j++) {
      const Colour tint = b.varied(b.base, 0.3);
      addFan(b, node + polar(e + j * 1.1, (j ? 0.12 : 0.24) * size), e + j * 0.95, size * (j ? 0.72 : 0.92), tint,
             {.lobes = 3, .depth = is_coriander ? 0.26 : 0.3, .teeth = 1, .tooth = is_coriander ? 0.1 : 0.06,
              .span = is_coriander ? 1.15 : 0.92, .tilt = 1.45 + 0.45 * b.random(), .droop = 0.18, .pleat = 0.07,
              .rows = is_coriander ? 2 : 3, .basal = 0.8, .round = is_coriander ? 0.45 : 0.8, .seg = 4});
    }
  }
}

// Papery pointed florets pack a dome and hide its centre.
void addChiveHead(Brush& b, const V3& tip) {
  const V3 centre = tip + upward * 0.03;
  b.bead(centre, 0.028, 0.026, b.accent * 0.8, {.rows = 3, .cols = 7, .tile = 2});
  for (int k = 0; k < 76; k++) {
    const double y = 1 - 1.7 * (k + 0.5) / 76, tilt = std::acos(y);
    const Colour tint = b.accent.lerp(white, 0.35 * b.rng());
    addSheet(b, centre + polar(k * golden, sqrt(1 - y * y), y) * 0.017, k * golden, 0.048, 0.0115, tint,
             {.from = tilt, .to = tilt + 0.25 * b.random(), .widest = 0.5, .narrow = 0.35, .tip = 1, .cup = 0.7,
              .tile = 2, .cols = 2, .rows = 3, .light = {0.72, 1.08}});
  }
}

void addParsley(Brush& b, const Brush::Path& path, double a) {
  const double size = b.width * 1.18 * (0.85 + 0.3 * b.rng()), d = a + 1.9;
  addSpray(b, path(1), a, size);
  const V3 node = path(0.6), end = node + polar(d, 0.13, 0.12);
  addHairBetween(b, node, end, 0.006, b.base, {.taper = 0.3});
  addSpray(b, end, d, size * 0.85);
}

// Coriander keeps low leafy shoots between its tall flowering stems.
void addCoriander(Brush& b, const Brush::Path& path, double a, bool is_flowering) {
  if (is_flowering) {
    const Colour colour = b.accent.lerp(white, 0.6), heart = b.accent.lerp(Colour("#e6b8cf"), 0.25);
    addUmbel(b, path(1), 0.1, {8, 10, 0.12, 0.27, colour, heart});
    // Side branches end in smaller umbels just below the first.
    for (int j = 0; j < 2; j++) {
      const V3 node = path(0.62 + 0.16 * j), end = node + polar(a + 2 + j * 2.6, 0.11, 0.2 - 0.04 * j);
      addHairBetween(b, node, end, 0.006, b.base, {.rows = 1, .taper = 0.4});
      addUmbel(b, end, 0.075, {7, 8, 0.14, 0.27, colour, heart});
    }
  }
  const double size = b.width * 1.1 * (0.85 + 0.3 * b.rng());
  if (!is_flowering) addSpray(b, path(1), a, size);
  for (int j = 0; j < 2; j++) {
    const double d = a + j * golden;
    const V3 from = path(0.08 + 0.05 * j), end = from + polar(d, 0.15 + 0.05 * b.rng(), 0.2 + 0.09 * j);
    addHairBetween(b, from, end, 0.006, b.base, {.taper = 0.3}, 0.03);
    addSpray(b, end, d, size);
  }
  for (int j = 0; is_flowering && j < 3; j++) addPlume(b, path(0.46 + 0.17 * j), a + 1 + j * 2.4, 0.16, b.base);
}

// Two-lipped flowers sit in spaced whorls around a square stalk.
void addSageFlowers(Brush& b, const Brush::Path& path, double a) {
  const Colour calyx = b.base.lerp(b.accent, 0.35), lip = b.accent.lerp(white, 0.22);
  for (int j = 0; j < 7; j++) {
    const V3 at = path(0.68 + 0.052 * j);
    const double size = 0.036 * (1 - 0.07 * j);
    for (int k = 0; k < 5; k++) {
      const double d = a + j * 0.6 + k * tau / 5;
      addHair(b, [&](double t) { return at + polar(d, 0.7, 0.75) * (0.017 * t); }, 0.0105, calyx,
              {.rows = 1, .taper = -0.3});
      const V3 mouth = at + polar(d, 0.014, 0.011);
      addSheet(b, mouth, d, size, size * 0.24, b.accent,
               {.from = 0.55, .to = 1.9, .widest = 0.6, .narrow = 0.6, .tip = 0.55, .cup = 0.8, .tile = 2, .cols = 2,
                .rows = 3});
      addSheet(b, mouth, d, size * 0.85, size * 0.36, lip,
               {.from = 1.35, .to = 2.7, .widest = 0.75, .narrow = 0.35, .tip = 0.4, .cup = -0.3, .tile = 2,
                .cols = 2, .rows = 3});
    }
  }
}

// Mint, sage, thyme and basil: leaves in pairs, and spikes of flowers on two of three shoots.
void addPairedLeaves(Brush& b, int i, const Brush::Path& path, double a) {
  const std::string_view f = b.form;
  const bool is_mint = f == "mint", is_sage = f == "sage", is_thyme = f == "thyme", is_basil = f == "basil";
  const bool has_spike = !is_basil && i % 3 != 2;
  const double top = !has_spike ? 1 : is_sage ? 0.62 : is_thyme ? 0.86 : 0.76;
  const int pairs = is_thyme ? 11 : is_mint ? 8 : 6;
  for (int j = 0; j < pairs; j++) {
    const double t = top * (is_thyme ? 0.12 + 0.88 * j / (pairs - 1) : 0.16 + 0.84 * j / (pairs - 1));
    const double grow = sin(PI * min(1.0, 0.22 + 0.72 * (t / top))) * 0.65 + 0.38;
    const bool is_last = j == pairs - 1 && (has_spike || !is_sage);
    for (const double side : {0.0, PI}) {
      const double d = a + side + PI * j / 2 + 0.2 * b.random();
      const V3 at = path(t);
      const double open = (is_last ? 0.55 : 0.95) + 0.2 * b.random();
      if (is_thyme) {
        addSheet(b, at, d, 0.058, 0.0145, b.base.lerp(Colour("#9aa585"), 0.35),
                 {.from = open, .to = open + 0.3, .widest = 0.5, .narrow = 0.4, .cup = -0.3, .cols = 2, .rows = 3});
        continue;
      }
      const double length = grow * (is_basil ? 0.215 : is_mint ? 0.17 : 0.21);
      const V3 stalk = at + polar(d, 0.8, 0.45) * (length * (is_sage ? 0.34 : is_basil ? 0.2 : 0.08));
      addHairBetween(b, at, stalk, 0.0062, b.base, {.rows = 1, .taper = 0.2});
      // Blades of basil dome between the veins. Those of mint and sage stay flatter.
      SheetStyle leaf{.from = open, .to = open + (is_basil ? 1.05 : 0.65),
                      .widest = is_basil ? 0.46 : is_mint ? 0.36 : 0.5, .narrow = is_basil ? 0.42 : 0.55,
                      .tip = is_basil ? 0.72 : is_mint ? 1 : 0.6, .cup = is_basil ? -0.42 : 0.06,
                      .fold = is_basil ? 0.24 : 0.14, .wave = is_basil ? 0.03 : 0, .tooth = is_mint ? 0.2 : 0,
                      .cols = is_basil ? 6 : 4, .rows = is_mint ? 11 : 8, .rib = is_basil ? 0.12 : 0.22};
      if (is_basil)
        leaf.paint = [](double s, double x, const Colour& c) { return c * (1 + 0.07 * cos(22 * s - 8 * abs(x))); };
      else if (is_sage)
        leaf.paint = [](double s, double x, const Colour& c) {
          return c.lerp(white, 0.1 * (0.5 + 0.5 * cos(40 * s) * cos(17 * x)));
        };
      addSheet(b, stalk, d, length, length * (is_basil ? 0.31 : is_mint ? 0.2 : 0.165),
               is_basil ? b.base.lerp(b.accent, 0.35 * pow(t / top, 3)) : b.base, leaf);
    }
  }
  // Side shoots fill the axils of basil with young leaves.
  for (int j = 1; is_basil && j < 5; j++)
    for (const double side : {0.0, PI})
      for (const double turn : {-0.7, 0.7}) {
        const double d = a + side + PI * j / 2;
        addSheet(b, path(0.16 + 0.168 * j) + polar(d, 0.02, 0.03), d + turn, 0.095, 0.03, b.base.lerp(b.accent, 0.4),
                 {.from = 0.4, .to = 1.3, .widest = 0.45, .narrow = 0.4, .tip = 0.75, .cup = -0.35, .rows = 5});
      }
  // A spreading tuft of young leaves closes a shoot of sage that has no flowers.
  for (int j = 0; is_sage && !has_spike && j < 6; j++)
    addSheet(b, path(1), a + j * golden, 0.1 - 0.008 * j, 0.0165, b.base.lerp(white, 0.12),
             {.from = 0.85 - 0.11 * j, .to = 1.45 - 0.14 * j, .narrow = 0.5, .tip = 0.7, .cup = 0.06, .fold = 0.16,
              .cols = 2, .rows = 6});
  if (!has_spike) return;
  if (is_sage) return addSageFlowers(b, path, a);
  const int whorls = is_thyme ? 5 : 13;
  for (int j = 0; j < whorls; j++) {
    const double s = double(j) / whorls, ring = (is_thyme ? 0.015 : 0.0135) * (1 - 0.72 * pow(s, 1.5));
    const V3 at = path(is_thyme ? 0.86 + 0.035 * j : 0.78 + 0.225 * pow(s, 0.9));
    if (is_mint) b.bead(at, ring * 0.85, 0.009, b.base.lerp(b.accent, 0.4), {.rows = 2, .cols = 5});
    for (int k = 0; k < 6; k++) {
      const V3 d = polar(a + j * 0.7 + k * tau / 6, 0.95, 0.35);
      addFloret(b, at + d * ring, d, (is_thyme ? 0.015 : 0.0115) * (1 - 0.45 * s), b.varied(b.accent, 0.5),
                {.points = 4, .cup = 0.75, .heart = b.accent * 0.75, .depth = 0.35, .angle = double(k)});
    }
  }
}

void kitchen(Brush& b) {
  const std::string_view f = b.form;
  const bool is_dill = f == "dill", is_thyme = f == "thyme", is_chives = f == "chives", is_parsley = f == "parsley";
  const bool is_coriander = f == "coriander";
  const double girth = is_chives                     ? b.width
                       : is_parsley || is_coriander ? 0.0075
                       : is_dill                     ? 0.0062
                       : is_thyme                    ? 0.006
                       : f == "basil"                ? 0.0125
                                                     : 0.0095;
  const double wide = is_thyme       ? 0.92
                      : is_chives    ? 0.52
                      : is_parsley   ? 0.56
                      : is_dill      ? 0.26
                      : is_coriander ? 0.42
                                     : 0.46;
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + i * golden, q = sqrt((i + 0.1) / b.count), reach = q * wide;
    // Shoots of sage without flowers stay down among the leaves.
    const double h = (1 - q * (is_thyme ? 0.5 : 0.34)) * (0.79 + 0.36 * b.rng()) *
                     (is_coriander && i % 2 ? 0.5 : f == "sage" && i % 3 == 2 ? 0.62 : 1);
    const Brush::Path path = [&](double t) {
      return polar(a + 0.16 * sin(t * 5 + i), reach * (0.19 + 0.81 * pow(t, 1.56)),
                   h * t * (is_chives ? 1 - 0.42 * q * t : 1));
    };
    const Colour tint =
        is_thyme ? Colour("#8b663f") : b.varied(b.base).lerp(Colour("#8a5a55"), f == "mint" ? 0.35 : 0);
    b.sweep(path, [&](double t) { return girth * (1 - (is_chives ? 0.995 * pow(t, 7) : 0.62 * t)); }, tint,
            {.rows = b.close ? 12 : 8, .cols = is_chives ? 6 : 4});
    if (is_chives) {
      if (i % 9 == 0) addChiveHead(b, path(1));
    } else if (is_dill) {
      addUmbel(b, path(1), 0.15, {19, 9, 0.05, 0.15, b.accent, b.accent * 0.75});
      for (int j = 0; j < 5; j++)
        addPlume(b, path(0.12 + 0.165 * j), a + golden * j, 0.29 - 0.03 * j,
                 b.base.lerp(Colour("#7fa35c"), 0.3 * b.rng()));
    } else if (is_parsley) {
      addParsley(b, path, a);
    } else if (is_coriander) {
      addCoriander(b, path, a, i % 2 == 0);
    } else {
      addPairedLeaves(b, i, path, a);
    }
  }
}

}  // namespace

Form edibleForm(const Row& nature) {
  return nature.is("collection", "berries") ? berries : nature.is("collection", "kitchen") ? kitchen : nullptr;
}

}  // namespace treegen
