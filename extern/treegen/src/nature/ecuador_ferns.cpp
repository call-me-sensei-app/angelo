// Ferns of Ecuador, two of them as tall as trees. Ported from nature/ecuador-ferns.js.
#include "nature/forms.hpp"
#include "nature/parts.hpp"

namespace treegen {

using std::abs, std::cos, std::max, std::pow, std::sin, std::sqrt;

namespace {

// A trunk with the stubs of old leaves. Croziers unfurl on the upper side of young stalks.
void addTrunk(Brush& b, const V3& top) {
  b.sweep([&](double t) { return top * t; }, [](double t) { return 0.028 + 0.008 * pow(t, 4); }, Colour("#563a28"),
          {.rows = 18, .cols = 12});
  for (int i = 0; i < 122; i++)
    b.bead(top * (i / 122.0) + polar(b.phase + golden * i, 0.028), 0.008, 0.023, b.accent,
           {.rows = 4, .cols = 5, .depth = 0.693});
  for (int i = 0; i < 3; i++) {
    const double a = b.phase + i * golden;
    const V3 end = top + polar(a, 0.07, 0.146 + 0.03 * b.random());
    b.stem(top, end, 0.008, 0.005, b.accent);
    b.sweep([&](double t) { return end + polar(a, 0.029 * (1 - (1 - t) * cos(8 * t)), 0.029 * (1 - t) * sin(8 * t)); },
            0.004, b.accent, {.rows = 18});
  }
}

// A rosette of undivided leaves.
void nestFern(Brush& b) {
  const Colour green("#5c9a3a"), rib("#3d4a22");
  for (int i = 0; i < b.count; i++) {
    const double theta = 0.056 + 1.389 * (i + 0.5) / b.count, length = 0.796 * (0.91 + 0.14 * b.rng());
    b.blade({}, b.phase + i * golden, length * cos(theta), length * sin(theta), b.width, b.base,
            {.rows = 32, .cols = 6, .tile = 3, .arch = 0.161, .twist = b.random() * 0.428, .power = 0.548,
             .flare = 0.482, .ripple = 0.1,
             // A fine toothed edge and a narrow midrib on plain bright green.
             .edge = [](double t, double x) { return 1 + (abs(x) > 0.9 ? 0.035 * cos(32 * PI * t) : 0); },
             .paint = [&](double, double x, const Colour& c) {
               const Colour tint = c.lerp(green, 0.55) * 1.05;
               return abs(x) < 0.04 ? tint.lerp(rib, 0.4) : tint;
             }});
  }
}

// Fronds of tree ferns divide again. Each pinna droops from its own midrib and carries narrow pinnules that shorten
// towards its tip.
void addPinna(Brush& b, const V3& at, double a, double reach, double u, const Colour& colour) {
  const V3 along = polar(a), across = polar(a + PI / 2);
  const auto rib = [&](double v) { return at + along * (reach * v) + upward * (reach * (0.1 * v - 0.36 * v * v)); };
  addHair(b, rib, 0.0034, colour.lerp(b.accent, 0.45), {.taper = 0.5});
  const double shrink = 1 - 0.35 * pow(u, 3);
  const int n = int(max(4.0, rounded(13 * (1 - 0.55 * pow(u, 3)))));
  for (int k = 0; k < n; k++)
    for (const int side : {-1, 1}) {
      const double v = 0.07 + 0.9 * (k + 0.5) / n, size = 0.0305 * pow(sin(PI * (0.2 + 0.74 * v)), 0.7) * shrink;
      const V3 node = rib(v), dir = (across + along * (0.42 * side)) * side;
      addHair(b, [&](double q) { return node + dir * (size * q) + upward * (-size * 0.3 * q * q); }, reach * 0.88 / n,
              colour * (0.95 + 0.2 * v), {.rows = 1, .taper = 0.62, .tile = 1});
    }
}

// Fronds with leaflets on both sides.
void fern(Brush& b) {
  const std::string_view f = b.form;
  const bool is_tall = f == "caracasana", is_tree = is_tall || f == "arborea", is_low = f == "lophosoria";
  const bool is_red = f == "brasiliense", has_fans = f == "macrophyllum";
  const V3 top = polar(b.phase, 0.023, is_tall ? 0.976 : is_tree ? 0.693 : is_low ? 0.188 : 0.056);
  if (is_tree) addTrunk(b, top);
  else b.stem({}, top, 0.039, 0.031, b.base);
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + i * golden, t = (i + 0.5) / b.count;
    const double theta = (is_tree ? -0.625 : is_low ? -0.274 : 0.056) + t * (is_tree ? 1.826 : is_low ? 1.44 : 1.389);
    const double length = (is_tall ? 0.47 : is_tree ? 0.6 : is_low ? 0.827 : 0.796) * (0.91 + 0.14 * b.rng());
    const auto path = [&](double s) {
      return top + polar(a, length * s * cos(theta), length * (s * sin(theta) + 0.769 * s * (1 - s)));
    };
    const bool is_young = (is_red && t > 0.812) || (has_fans && t > 0.887);
    const Colour& c = is_young ? b.accent : b.base;
    b.sweep(path, [](double s) { return 0.006 - 0.0049 * s; }, is_tree ? b.accent : has_fans ? Colour("#342619") : c,
            {.rows = 17, .cols = 5});
    LeafStyle leaflet{.rows = is_low ? 19 : 6, .cols = 2, .fold = 0.245, .power = has_fans ? 0.48 : 0.711,
                      .flare = has_fans ? 0.62 : 0.039};
    if (has_fans) leaflet.edge = [](double s, double x) { return 1 + 0.35 * x * sin(s * PI); };
    else if (!is_red) leaflet.edge = [](double s, double) { return 0.823 + 0.293 * cos(18 * PI * s); };
    leaflet.paint = [](double s, double x, const Colour& tint) {
      return tint * (1 + 0.18 * cos(18 * PI * s) - 0.09 * abs(x));
    };
    const int pairs = has_fans ? 7 : is_tree || is_low ? 19 : 28;
    for (int j = 0; j < pairs; j++)
      for (const int side : {-1, 1}) {
        const double u = (j + 0.48 + 0.236 * side) / pairs;
        const double l = b.width * (has_fans ? 0.864 : 1.05) * sqrt(1 - pow(u, 1.87)) * (is_low ? 1.31 - 0.54 * u : 1);
        if (is_tree) {
          addPinna(b, path(0.201 + 0.796 * u), a + side * (1.45 - 0.62 * u * u), l * (is_tall ? 1.42 : 1.36), u, c);
          continue;
        }
        leaflet.arch = l * 0.197;
        b.blade(path(0.201 + 0.796 * u), a + side * (1.418 - 0.555 * u), l, (has_fans ? -0.257 : -0.127) * l,
                has_fans ? 0.063 : is_red ? 0.018 : 0.021, c, leaflet);
      }
  }
}

}  // namespace

Form ecuadorFernForm(const Row& nature) {
  const std::string_view f = nature.text("form");
  if (f == "serratum") return nestFern;
  return isOneOf(f, {"caracasana", "arborea", "lophosoria", "brasiliense", "macrophyllum"}) ? fern : nullptr;
}

}  // namespace treegen
