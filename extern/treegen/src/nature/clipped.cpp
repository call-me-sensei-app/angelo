// Clipped hedges, balls and spirals, and lawns. Ported from nature/clipped.js.
#include "nature/forms.hpp"

namespace treegen {

using std::abs, std::cos, std::max, std::min, std::pow, std::sin, std::sqrt, std::tan;

namespace {

// A point of the clipped surface and which way it faces.
struct Skin {
  V3 place, normal;
};

// The shell under the leaves is slightly uneven.
double lump(const Brush& b, const V3& p) {
  return 0.012 * (sin(p.x * 9 + b.phase) + sin(p.y * 11 + p.z * 7) + sin(p.z * 13 - p.x * 5));
}

struct LeafSize {
  double length, width, lift;
};

// One leaf is six triangles, so the shell can carry thousands of small ones.
void addLeaf(Brush& b, const Skin& skin, const LeafSize& size) {
  const V3 n = skin.normal;
  const double a = b.rng() * tau;
  const V3 side = (abs(n.y) > 0.8 ? V3{1, 0, 0} : upward).cross(n).normalized(), other = n.cross(side);
  const V3 at = skin.place + n * lump(b, skin.place);
  const V3 dir = (side * cos(a) + other * sin(a) + n * size.lift).normalized();
  const Colour tint = b.varied(b.base.lerp(b.accent, 0.12 + 0.5 * b.rng()), 0.5);
  b.rng();  // decides in JavaScript whether the leaf disappears from afar
  b.blade(at, dir, size.length, 0, size.width, tint,
          {.rows = 3, .cols = 1, .tile = 2, .arch = size.length * 0.08, .power = 0.6,
           .paint = [](double, double, const Colour& c) { return c * 1.1; }, .axis = n});
}

// Small panels keep the painted leaves near life size on every form. `point(u, t)` gives a Skin and `tone(place)` the
// light on it.
template <typename Point, typename Tone>
void addPanel(Brush& b, int n, const Point& point, const Tone& tone) {
  // Every panel faces outward, which keeps its shadows on the correct side.
  const Skin middle = point(0.5, 0.5);
  const V3 du = point(0.6, 0.5).place - middle.place, dt = point(0.5, 0.6).place - middle.place;
  const bool is_flipped = du.cross(dt).dot(middle.normal) < 0;
  b.patch(n, n, 1, [&](double u, double t) -> Brush::Dot {
    const Skin skin = point(is_flipped ? 1 - u : u, t);
    const V3 at = skin.place + skin.normal * lump(b, skin.place);
    return {at, b.base.lerp(b.accent, 0.2) * tone(at)};
  });
}

// A box with rounded edges.
void hedge(Brush& b) {
  constexpr double round = 0.055;
  const V3 half{b.width, 0.48, 0.33};
  const auto surface = [&](int axis, int sign, double x, double y) -> Skin {
    const V3 p = axis == 0   ? V3{sign * half.x, y, x}
                 : axis == 1 ? V3{x, sign * half.y, y}
                             : V3{x, y, sign * half.z};
    V3 inner;
    for (int i = 0; i < 3; i++) inner[i] = max(round - half[i], min(half[i] - round, p[i]));
    const V3 normal = (p - inner).normalized();
    return {inner + normal * round + V3{0, half.y, 0}, normal};
  };
  struct Face {
    int axis, sign;
    double x, y;
  };
  const Face faces[] = {{2, 1, half.x, half.y}, {2, -1, half.x, half.y}, {1, 1, half.x, half.z},
                        {0, 1, half.z, half.y}, {0, -1, half.z, half.y}};
  double area = 0;
  for (const Face& face : faces) area += face.x * face.y;
  for (const auto& [axis, sign, x, y] : faces) {
    const int nx = max(1, int(rounded(2 * x / 0.42))), ny = max(1, int(rounded(2 * y / 0.42)));
    for (int i = 0; i < nx; i++)
      for (int j = 0; j < ny; j++)
        addPanel(b, b.close ? 7 : 4, [&](double u, double t) {
          return surface(axis, sign, x * (2 * (i + u) / nx - 1), y * (2 * (j + t) / ny - 1));
        }, [](const V3& p) { return 0.72 + 0.34 * clamp(p.y / 0.96); });
    const int leaves = int(rounded((b.close ? 4200 : 2350) * x * y / area));
    for (int k = 0; k < leaves; k++) {
      const double across = x * b.random(), along = y * b.random(), length = 0.034 + 0.016 * b.rng();
      addLeaf(b, surface(axis, sign, across, along), {length, 0.0125, 0.2 + 0.5 * b.rng()});
    }
  }
}

void addTrunk(Brush& b, double height, double tip) {
  b.stem({}, upward * height, 0.036, tip, Colour("#654734"), {.cols = 9});
}

// The sides of a cube, blown up to a ball.
void ball(Brush& b) {
  addTrunk(b, 0.64, 0.026);
  const V3 centre{0, 0.66, 0};
  const double w = b.width;
  for (const V3& axis : {V3{1, 0, 0}, V3{-1, 0, 0}, V3{0, 1, 0}, V3{0, -1, 0}, V3{0, 0, 1}, V3{0, 0, -1}}) {
    const V3 side = axis.y != 0 ? V3{1, 0, 0} : upward, other = axis.cross(side);
    for (int i = 0; i < 4; i++)
      addPanel(b, b.close ? 8 : 5, [&](double u, double t) -> Skin {
        const V3 d = (axis + side * tan((i % 2 + u - 1) * PI / 4) + other * tan((i / 2 + t - 1) * PI / 4)).normalized();
        return {centre + d * w, d};
      }, [](const V3& p) { return 0.7 + 0.36 * clamp((p.y - 0.3) / 0.7); });
  }
  const int leaves = b.close ? 3300 : 1950;
  for (int j = 0; j < leaves; j++) {
    const double y = 1 - 2 * (j + 0.5) / leaves;
    const V3 d = polar(j * golden, sqrt(1 - y * y), y);
    const double length = 0.03 + 0.012 * b.rng();
    addLeaf(b, {centre + d * (w * 0.995), d}, {length, 0.0115, 0.2 + 0.5 * b.rng()});
  }
}

// A ribbon of clipped yew that winds up the stem and thins toward the top.
void spiral(Brush& b) {
  addTrunk(b, 0.93, 0.014);
  const auto place = [&](double t, double a) -> Skin {
    const double spin = b.phase + tau * 3.35 * t;
    const double r = (0.115 - 0.055 * t) * sqrt(min(1.0, (t + 0.004) * 26)) * sqrt(min(1.0, (1.004 - t) * 26));
    const V3 n = polar(spin) * cos(a) + upward * sin(a);
    return {polar(spin, b.width * (1 - 0.86 * t), 0.15 + 0.79 * t) + n * r, n};
  };
  // Even spacing along the ribbon, although each turn is shorter than the last.
  const auto along = [](double s) { return (1 - sqrt(1 - s * (1 - 0.14 * 0.14))) / 0.86; };
  constexpr int steps = 13;
  for (int i = 0; i < steps; i++)
    for (int j = 0; j < 2; j++)
      addPanel(b, b.close ? 11 : 8, [&](double u, double t) { return place(along((i + t) / steps), (j + u) * PI); },
               [](const V3& p) { return 0.98 + 0.4 * clamp(p.y); });
  const int leaves = b.close ? 3200 : 2250;
  for (int j = 0; j < leaves; j++) {
    const double t = along((j + b.rng()) / leaves), a = b.rng() * tau, length = 0.02 + 0.01 * b.rng();
    addLeaf(b, place(t, a), {length, 0.0036, 0.25 + 0.55 * b.rng()});
  }
}

// A cut turf: a layer of soil, a mat of grass and mown stripes that lean both ways.
void lawn(Brush& b) {
  constexpr double soil = 0.36;
  const double w = b.width;
  for (int i = 0; i < 4; i++)
    for (int j = 0; j < 4; j++)
      b.patch(2, 2, 1, [&](double u, double t) -> Brush::Dot {
        return {{w * ((i + u) / 2 - 1), soil + 0.1, w * ((j + t) / 2 - 1)},
                b.base.lerp(b.accent, 0.16 + 0.24 * (i % 2)) * 0.86};
      });
  const auto edge = [](double x) { return 0.05 * sin(x * 3.1) + 0.03 * sin(x * 7.7); };
  const Colour earth("#5b4433");
  for (int side = 0; side < 4; side++)
    b.patch(2, b.close ? 32 : 20, 3, [&](double u, double t) -> Brush::Dot {
      const double s = w * (2 * u - 1), out = w + (t < 1 ? edge(s + side * 9) * (1 - t) - 0.06 : 0);
      const double y = t * (soil + 0.1);
      const V3 sides[] = {{s, y, out}, {out, y, -s}, {-s, y, -out}, {-out, y, s}};
      return {sides[side], (t == 1 ? b.base : earth) * (0.8 + 0.2 * t)};
    });
  const int rows = b.close ? 92 : 68;
  for (int i = 0; i < rows; i++)
    for (int j = 0; j < rows; j++) {
      const double x = w * (2 * (i + b.rng()) / rows - 1), z = w * (2 * (j + b.rng()) / rows - 1);
      const bool is_light = int(clamp((x / w + 1) / 2) * 4 * 0.9999) % 2;
      const double dir = (is_light ? PI / 2 : -PI / 2) + b.random() * 0.9;
      const double length = 0.2 + 0.12 * b.rng(), rise = 0.34 + 0.16 * b.rng();
      const Colour tint = b.base.lerp(b.accent, (is_light ? 0.42 : 0.17) + 0.2 * b.rng());
      b.blade({x, soil + 0.08, z}, dir, length, rise, 0.034, b.varied(tint, 0.35),
              {.rows = 2, .cols = 1, .tile = 2, .arch = 0.05, .power = 0.4, .flare = -1});
    }
}

}  // namespace

Form clippedForm(const Row& nature) {
  if (!nature.is("kind", "landscaping")) return nullptr;
  const std::string_view form = nature.text("form");
  return form == "lawn" ? lawn : form == "hedge" ? hedge : form == "ball" ? ball : spiral;
}

}  // namespace treegen
