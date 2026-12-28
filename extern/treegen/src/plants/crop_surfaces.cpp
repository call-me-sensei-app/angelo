#include "plants/crop_surfaces.hpp"

namespace treegen {

using std::abs, std::cos, std::exp, std::max, std::pow, std::sin, std::sqrt;

namespace {

const Colour pale("#dbed92"), red("#ae1934"), stripe("#132e19"), seed_colour("#f2d890");

bool isOneOf(std::string_view word, std::initializer_list<std::string_view> list) {
  return std::ranges::find(list, word) != list.end();
}

// Finds the row of a table by its first member. The last row holds what is usual.
template <typename Kind, size_t count>
const Kind& kindNamed(const Kind (&kinds)[count], std::string_view name) {
  for (const Kind& kind : kinds)
    if (kind.name == name) return kind;
  return kinds[count - 1];
}

struct FruitKind {
  std::string_view name;
  int lobes = 0;
  double depth = 0;  // of the furrows between the lobes
  double inset = 0;  // of both poles
  int columns = 20, rows = 16;
};
constexpr FruitKind fruit_kinds[] = {
    {"pumpkin", 12, 0.095, 0.19, 48}, {"tomato", 7, 0.043, 0.16}, {"pepper", 4, 0.13, 0.135, 28},
    {"squash", 9, 0.037},             {"onion", 14, 0.012},       {"berry", 6, 0.016, 0, 32},
    {"melon", 0, 0, 0, 64, 24},       {""},
};

// How wide a fruit is at the height z, from -1 to 1.
double widthAt(std::string_view kind, double z) {
  const double r = sqrt(max(0.0, 1 - z * z));
  if (kind == "berry") return pow(r, 1.18) * (1 + 0.39 * z);
  if (kind == "eggplant") return r * (0.91 - 0.34 * z + 0.13 * cos(PI * (z + 0.45)));
  if (kind == "pepper") return pow(r, 0.55) * (1 + 0.13 * z);
  if (kind == "cucumber") return pow(r, 0.57);
  if (kind == "tomato") return pow(r, 0.85);
  if (kind == "squash") return pow(r, 0.76) * (1 - 0.25 * z);
  if (kind == "onion") return r * (1 - 0.21 * z) + 0.13 * pow(max(z, 0.0), 5);
  return r;
}

// The outline of a leaf. It is widest where its rise from the stalk gives way to its fall to the tip.
struct LeafKind {
  std::string_view name;
  double rise, fall;
  double half;  // of its width
  int rows, columns;
  double lobes = 0, cut = 0;  // how many teeth or lobes, and how deep the cuts between them are
};
constexpr LeafKind leaf_kinds[] = {
    {"soy", 0.5, 0.95, 0.76, 10, 6},
    {"bean", 0.42, 0.95, 0.84, 10, 6},
    {"pea", 0.5, 0.56, 0.68, 8, 4},
    {"peanut", 0.7, 0.45, 0.58, 8, 4},
    {"lentil", 0.5, 0.55, 0.26, 4, 2},
    {"chickpea", 0.45, 0.6, 0.5, 8, 2, 3.5, 0.3},
    {"potato", 0.45, 0.8, 0.74, 9, 4},
    {"tomato", 0.42, 0.8, 0.76, 14, 6, 3, 0.52},
    {"eggplant", 0.45, 0.7, 0.9, 16, 6, 2.6, 0.2},
    {"pepper", 0.6, 1.05, 0.95, 11, 6},
    {"sunflower", 0.36, 0.92, 0.95, 18, 6, 6, 0.09},
    {"rape", 0.85, 0.5, 1, 18, 6, 3.4, 0.42},
    {"beet", 0.45, 0.62, 0.95, 14, 8},
    {"radish", 0.8, 0.45, 0.95, 16, 6, 2.6, 0.32},
    {"lettuce", 0.62, 0.42, 1, 20, 14},
    {"cabbage", 0.5, 0.3, 1, 18, 12},
    {"berry", 0.48, 0.48, 1, 24, 8, 10, 0.112},
};

}  // namespace

void CropSurfaces::corner(const V3& position, const Colour& colour, int panel, double u, double v, int column, int row,
                          int columns) {
  vertex(position, panel, u, v, colour);
  if (column && row) stitch(sink().count - 1, uint32_t(columns));
}

void CropSurfaces::fruit(const V3& centre, const V3& axis, double radius, double height, const Colour& colour,
                         std::string_view kind) {
  const Frame around(axis);
  const auto& [name, lobes, depth, inset, columns, rows] = kindNamed(fruit_kinds, kind);
  const bool is_melon = kind == "melon", is_onion = kind == "onion", is_buried = is_onion || kind == "root";
  const bool is_glossy = kind == "tomato" || kind == "pepper";
  const double start = is_buried ? std::asin((-centre.y - 0.001) / height) : -PI * 0.5;
  for (int j = 0; j <= rows; j++) {
    const double v = (j + 0.002) / (rows + 0.004), z = sin(start + (PI * 0.5 - start) * v);
    const double girth = widthAt(kind, z);
    for (int i = 0; i <= columns; i++) {
      const double u = double(i) / columns, a = u * 2 * PI;
      const double wave = cos(a * lobes + 0.13 * sin(4 * z));
      const V3 place = centre + axis * (height * z * (1 - inset * pow(z, 10) + inset * 0.42 * wave * pow(z, 4))) +
                       around(a) * (radius * girth * (1 + depth * wave));
      Colour c = colour * ((0.84 + 0.19 * z) * (1 + wave * depth * 1.58));
      if (is_buried) c *= 0.66 + 0.46 * clamp(place.y / height * 1.53) + 0.043 * sin(a * 28 + v);
      if (is_melon) {
        const double band = sin(10 * a + sin(29 * z + cos(4 * a)) * 0.68 + sin(13 * z + 3 * a) * 0.43);
        c = c.lerp(stripe, clamp(0.46 + band * 1.07) * 0.93);
      }
      if (is_glossy) c = c.lerp(pale, 0.055 * pow(max(0.0, z), 6));
      if (is_onion) c = c.lerp(pale, pow(max(0.0, z), 3) * 0.78);
      corner(place, c, 3, u, v, i, j, columns);
    }
  }
  if (kind != "berry") return;
  for (int i = 0; i < 78; i++) {
    const double z = (i + 0.5) / 78 * 1.76 - 0.88;
    const V3 place = centre + axis * (height * z) + around(i * 2.39996) * (widthAt(kind, z) * radius * 0.996);
    bead(place, axis, 0.031 * radius, 0.056 * radius, seed_colour, 4, 3);
  }
}

// The veins of squashes spread from the stalk. Each lobe is shaped around its own, so that outline and fold agree
// from both sides.
void CropSurfaces::palmate(const V3& base, const V3& direction, double length, double width, double rise, double arch,
                           const Colour& colour, std::string_view kind, double phase) {
  const bool is_melon = kind == "melon";
  constexpr int lobes = 5;
  const int columns = lobes * (is_melon ? 14 : 10), rows = is_melon ? 6 : 9;
  const double depth = is_melon ? 0.62 : kind == "squash" ? 0.36 : 0.19;
  const V3 side = direction.cross(up).normalized();
  for (int j = 0; j <= rows; j++) {
    const double v = (j + 0.01) / (rows + 0.01);
    for (int i = 0; i <= columns; i++) {
      const double t = double(i) / columns * 2 - 1, a = t * (is_melon ? 2.32 : 2.65);
      const double wave = 0.5 + 0.5 * cos(t * lobes * PI);
      double edge = (1 - depth * pow(1 - wave, is_melon ? 1.9 : 2.26)) * (1 - (is_melon ? 0.42 : 0.52) * t * t);
      // The lobes of melons are cut again into blunt side lobes.
      if (is_melon) edge *= 1 - 0.36 * (0.5 - 0.5 * cos(t * lobes * 3 * PI)) * (0.35 + 0.65 * wave);
      else edge *= 0.982 + 0.018 * cos(a * 23 + phase);
      const double reach = edge * v;
      V3 place = base + direction * (cos(a) * length * reach) + side * (sin(a) * width * reach * 1.26);
      const double roll = 0.113 * sin(phase + v * 2) * sin(a);
      place.y += rise * reach * (is_melon ? 0.2 : 0.6) + arch * (is_melon ? 0.9 : 1.4) * reach * (1 - reach) +
                 width * reach * (roll + 0.11 * (0.5 - wave) * v + 0.05 * sin(5 * a + phase) * v);
      const Colour shade = colour * (0.67 + 0.39 * v + 0.046 * wave);
      corner(place, shade.lerp(pale, pow(wave, 14) * (0.24 - 0.13 * v)), 0, (t + 1) * 0.5, v, i, j, columns);
    }
  }
}

void CropSurfaces::lamina(const V3& base, const V3& direction, double length, double width, double rise, double arch,
                          const Colour& colour, std::string_view kind, double phase) {
  if (kind == "squash" || kind == "melon" || kind == "cucumber")
    return palmate(base, direction, length, width, rise, arch, colour, kind, phase);

  const LeafKind& leaf = *std::ranges::find(leaf_kinds, kind, &LeafKind::name);
  const bool is_lettuce = kind == "lettuce", is_cabbage = kind == "cabbage", is_beet = kind == "beet";
  const bool is_head = is_lettuce || is_cabbage;
  const int rows = leaf.rows, columns = leaf.columns, veins = kind == "berry" ? 8 : 5;
  const double both = leaf.rise + leaf.fall;
  const double peak = pow(leaf.rise / both, leaf.rise) * pow(leaf.fall / both, leaf.fall);
  const double soft = is_lettuce ? 1 : is_cabbage ? 0.45 : is_beet ? 0.6 : 0.32;
  const double cup = is_cabbage ? 0.34 : is_lettuce ? 0.3 : 0.17;
  const Colour& vein_colour = is_beet ? red : pale;
  const V3 across = direction.cross(up).normalized();
  for (int j = 0; j <= rows; j++) {
    // Blunt tips need closer rows near the end to stay round.
    const double v = leaf.fall < 0.47 ? 1 - pow(1 - double(j) / rows, 1.6) : double(j) / rows;
    const double edge = 0.012 + pow(v, leaf.rise) * pow(max(0.0, 1 - v), leaf.fall) / peak;
    V3 middle = base + direction * (length * v);
    middle.y += rise * v + arch * 4 * v * (1 - v);
    const double roll = sin(phase + v * 2) * 0.16;
    for (int i = 0; i <= columns; i++) {
      const double u = double(i) / columns, x = 2 * u - 1, a = abs(x);
      const double tooth = leaf.lobes != 0 ? pow(abs(cos(PI * leaf.lobes * v + 0.2 * x)), 1.4) : 0;
      const double span = edge * width * leaf.half * (1 - pow(a, 1.6) * tooth * leaf.cut);
      V3 place = middle + across * (x * span);
      const double vein = cos(PI * 2 * (v * veins - a * 1.64 + x * 0.18));
      // Long, soft waves, well above the distance between the corners.
      const double wave = sin(9 * v + phase + 1.5 * x) + 0.4 * sin(15 * v - 2 * x - phase);
      place.y += span * (cup * x * x + roll * x) + width * soft * 0.17 * wave * a * a * edge;
      if (is_lettuce) {
        // A loose frill that runs around the whole free rim.
        const double sign = x > 0 ? 1 : x < 0 ? -1 : 0, end = pow(v, 5);
        place.y += width * 0.27 * pow(a, 2.4) * edge * sin(14 * v * sign + 3 * x + phase);
        place.y += width * 0.17 * end * sin(6.5 * x + phase * 2);
        place += direction * (width * 0.09 * end * cos(6.5 * x + phase));
      }
      const Colour shade = colour * ((0.7 + 0.4 * v) * (0.97 + vein * 0.03 + soft * 0.05 * wave * a));
      const double rib = exp(-a * (is_head ? 13 : 23)) * (1 - v * 0.8);
      const double share =
          rib * (is_beet ? 0.94 : is_head ? 0.62 : 0.29) + pow(max(0.0, vein), 12) * a * (is_beet ? 0.33 : 0.065);
      corner(place, shade.lerp(vein_colour, share), 0, u, v, i, j, columns);
    }
  }
}

void CropSurfaces::wrap(double phase, double radius, double reach, const Colour& colour) {
  const Frame around(up);
  const V3 out = around(phase), side = around(phase + PI / 2);
  constexpr int rows = 16, columns = 12;
  for (int j = 0; j <= rows; j++) {
    const double t = 1 - pow(1 - double(j) / rows, 1.5), latitude = -1.15 + t * (1.95 + reach);
    const double wide = 1.25 * pow(0.06 + 0.94 * t, 0.42) * sqrt(max(0.0, 1 - pow(t, 4)));
    const V3 spine = out * cos(latitude) + up * sin(latitude);
    for (int i = 0; i <= columns; i++) {
      const double x = double(i) / columns * 2 - 1, a = x * wide;
      // The rim stands a little proud, so that every leaf keeps an edge that can be seen.
      const double lift = radius * (1 + 0.035 * x * x + 0.015 * pow(t, 6) + 0.012 * sin(5 * x + 7 * t + phase));
      V3 place = spine * (cos(a) * lift) + side * (sin(a) * lift);
      place.y += 0.485;
      const double vein = pow(max(0.0, cos(PI * 2 * (t * 4.5 - abs(x) * 1.5))), 10);
      const double share = 0.75 * exp(-abs(x) * 12) * (1 - 0.6 * t) + 0.16 * vein * (1 - abs(x) * 0.5);
      const Colour shade = colour * (0.8 + 0.24 * t + 0.06 * x * x);
      corner(place, shade.lerp(pale, share), 0, double(i) / columns, t, i, j, columns);
    }
  }
}

void CropSurfaces::pod(const V3& base, const V3& direction, const V3& face, double length, double radius,
                       const Colour& colour, const PodStyle& style) {
  const auto& [flat, seeds, bend, beak, full] = style;
  const V3 across = direction.cross(face).normalized(), normal = across.cross(direction).normalized();
  constexpr int rows = 12, columns = 8;
  for (int j = 0; j <= rows; j++) {
    const double v = double(j) / rows, s = std::min(1.0, v / (1 - beak));
    const double body = pow(max(0.0, sin(PI * pow(s, 0.9))), full) * (1 + 0.1 * cos(2 * PI * seeds * s - PI));
    const double girth = radius * max(v > 1 - beak ? 0.14 * (1 - v) * 9 + 0.03 : 0.2, body);
    const V3 middle = base + direction * (length * v) + normal * (length * bend * 4 * v * (1 - v));
    for (int i = 0; i <= columns; i++) {
      const double u = double(i) / columns, a = u * 2 * PI;
      corner(middle + across * (cos(a) * girth) + normal * (sin(a) * girth * flat),
             colour * (0.84 + 0.14 * body + 0.1 * abs(cos(a))), 3, u, v, i, j, columns);
    }
  }
}

void paintCropSkins(Canvas& canvas, const Recipe& p, std::string_view form) {
  const Noise field(p.seed + 13);
  const int n = canvas.n, size = n / 4;
  const bool is_straight = isOneOf(
      form, {"leek", "onion", "wheat", "rice", "maize", "barley", "millet", "oats", "rye", "sorghum"});
  const bool is_waxy = isOneOf(form, {"cabbage", "canola", "leek"});
  const bool is_glossy = isOneOf(form, {"eggplant", "pepper", "strawberry", "tomato"});
  const bool is_stippled = isOneOf(form, {"cucumber", "courgette", "watermelon"});
  const bool is_courgette = form == "courgette", is_melon = form == "watermelon";
  // These blades use u for the angle around the stalk and v for the distance from it.
  const bool is_palmate = is_stippled || form == "pumpkin";
  for (const bool is_skin : {false, true}) {
    const int start = is_skin ? 3 * size : 2 * size;
    for (int y = 0; y < size; y++)
      for (int x = 0; x < size; x++) {
        const double u = (x + 0.5) / size, v = (y + 0.5) / size;
        // Those are read in their flat layout, so that nothing bends into rings.
        const bool is_fan = is_palmate && !is_skin;
        const double angle = (u * 2 - 1) * 2.5;
        const double nu = is_fan ? 0.5 + 0.49 * v * cos(angle) : u, nv = is_fan ? 0.5 + 0.49 * v * sin(angle) : v;
        const double grain = field.noise(nu, nv, 161, 132) - 0.5, mottle = field.noise(nu, nv, 9, 12) - 0.5;
        const double detail = field.noise(nu, nv, 39, 44) - 0.5;
        // Height and roughness follow the same features as the colour.
        double shade, relief, roughness, yellow;
        if (is_skin) {
          const double spots = pow(clamp((detail + 0.13) * 1.85), 6), stripes = field.noise(u, v, 61, 4) - 0.5;
          const double speckle = is_stippled ? 0.17 * spots + 0.094 * stripes : 0.033 * detail;
          shade = 0.93 + 0.067 * mottle + 0.048 * grain + speckle;
          yellow = 0.02 * grain + 0.022 * detail;
          relief = 0.006 * grain + 0.005 * detail + (is_stippled ? 0.029 * spots : 0.003 * stripes);
          roughness = (is_glossy ? 0.13 : 0.29) + 0.39 * p.roughness + 0.075 * detail;
        } else {
          const double lobe = (u - 0.5) * 5, half = (is_palmate ? abs(lobe - rounded(lobe)) : abs(u - 0.5)) * 2;
          const double rib = is_palmate ? exp(-half * (4 + 26 * v)) * (1 - 0.5 * v)
                                        : exp(-half * (31 + 22 * v)) * (1 - 0.78 * v);
          // Side veins leave each main vein at an angle and run out to the rim.
          const double branch =
              is_palmate ? 5.6 * v * (cos(half * 0.52) - 1.1 * sin(half * 0.52)) + 0.08 * mottle
                         : (is_straight ? u * 14 : 7 * (v - 0.234 * half - 0.073 * half * half)) + 0.12 * mottle;
          const double vein = pow(abs(cos(branch * PI)), 17) * (1 - 0.41 * half);
          const double net = pow(abs(cos(PI * (branch * 3.7 + half * 7 + 0.41 * detail))), 9);
          const double mottling =
              is_courgette ? 0.34 * clamp(4.5 * (field.noise(nu, nv, 23, 25) - 0.52)) * clamp(1.3 - 1.7 * half)
              : is_melon   ? 0.2 * clamp(1 - 2.6 * half)
              : is_palmate ? 0
                           : 0.022 * net;
          yellow = 0.025 * detail + 0.046 * mottle;
          shade = 0.857 + 0.133 * mottle + 0.065 * grain + 0.085 * detail + (is_palmate ? 0.055 : 0.16) * vein +
                  0.24 * rib + mottling;
          relief = 0.012 * grain + 0.026 * detail + (is_palmate ? 0.018 : 0.032) * vein + 0.087 * rib + 0.009 * net;
          roughness = (is_waxy ? 0.22 : 0.32) + 0.5 * p.roughness + 0.087 * detail;
        }
        const size_t pixel = size_t(start + y) * size_t(n) + size_t(start + x), k = pixel * 4;
        canvas.albedo[k] = toByte(255 * (shade + yellow));
        canvas.albedo[k + 1] = toByte(255 * shade);
        canvas.albedo[k + 2] = toByte(255 * (shade - yellow));
        canvas.height[pixel] = float(relief);
        canvas.orm[k + 1] = toByte(255 * roughness);
      }
  }
}

}  // namespace treegen
