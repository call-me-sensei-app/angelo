// Orchids of Ecuador. Ported from nature/ecuador-orchids.js.
#include "nature/forms.hpp"
#include "nature/orchid.hpp"

namespace treegen {

using std::cos, std::max, std::pow, std::sin;

namespace {

const Colour ivory("#fffbe8"), gold("#f7bb28"), maroon("#692033"), white;

// Orchids that share the common flower plan of orchid.cpp.
bool isPlanned(std::string_view form) {
  return isOneOf(form, {"maxima", "sobralia", "vexillaria", "macrophylla", "medusae"});
}

OrchidStyle planOf(const Brush& b) {
  const std::string_view f = b.form;
  const Colour& accent = b.accent;
  if (f == "maxima")
    return {.sepal = {1, 0.17, 0.3, 2.35}, .petal = {0.98, 0.31, 1, 1.22}, .lip = "trumpet", .tint = accent,
            .lip_tint = accent.lerp(ivory, 0.55), .throat = gold, .curl = 0.05, .ruffle = 0.04, .lip_length = 1.05,
            .lip_size = 0.78, .lip_vein = Colour("#b30d7c"), .edge = accent.lerp(ivory, 0.7),
            .tube = accent.lerp(Colour("#8c1070"), 0.55)};
  if (f == "sobralia")
    return {.sepal = {1, 0.2, 0.4, 2.35}, .petal = {0.96, 0.32, 1, 1.2}, .lip = "trumpet",
            .tint = accent.lerp(ivory, 0.45), .lip_tint = Colour("#c02a86"), .throat = gold, .ruffle = 0.05,
            .lip_length = 1.15, .edge = Colour("#d861a6")};
  if (f == "vexillaria")
    return {.sepal = {0.62, 0.17, 0.6, 2.05}, .petal = {0.62, 0.23, 1, 0.95}, .lip = "skirt", .tint = accent,
            .lip_tint = accent.lerp(white, 0.25), .curl = 0.05, .lip_length = 1.2, .lip_spread = 1.02,
            // A yellow base with short dark streaks runs into the pale lip.
            .lip_paint = [](const Colour& c, double t, double x) {
              return t < 0.32 ? (sin(x * 26) > 0.35 && t > 0.1 ? maroon : gold).lerp(c, clamp((t - 0.16) * 4)) : c;
            }};
  if (f == "macrophylla")
    return {.sepal = {1.12, 0.3, 0.4, 2.1}, .petal = {0.66, 0.25, 0.7, 0.72}, .lip = "tongue",
            .tint = accent.lerp(Colour("#7d7a3e"), 0.55), .petal_tint = ivory, .lip_tint = ivory,
            .throat = ivory.lerp(Colour("#d9789a"), 0.35), .curl = 0.12, .lip_length = 0.52, .lip_spread = 0.5,
            .lip_wave = 0.03};
  return {.sepal = {0.95, 0.19, 0.4, 2.35}, .petal = {0.88, 0.075, 0.3, 1.3}, .lip = "fringe",  // medusae
          .tint = accent.lerp(Colour("#c9808a"), 0.5), .lip_tint = accent.lerp(Colour("#5a1024"), 0.6), .curl = 0.08,
          .column = Colour("#8c9a4a")};
}

struct Orchid {
  const std::string_view form;
  const bool is_spider = form == "caudata" || form == "arcuigera", is_tailed = form == "vampira";
  const bool is_ribbon = form == "longifolium", is_slipper = form == "besseae" || is_ribbon;
  const bool is_hooked = form == "gongora", is_star = form == "nocturnum";
};

enum class Part { dorsal, sepal, petal, lip };

// Length and width of a sepal, a petal or the lip, as shares of the size of the flower.
double lengthOf(const Orchid& f, Part part) {
  if (part == Part::lip) return f.is_spider || f.is_tailed ? 0.568 : 1.037;
  if (f.is_tailed) return 1.15;
  if (f.is_spider) return part == Part::petal ? 1.241 : part == Part::dorsal ? 1.793 : 2.19;
  return f.is_ribbon && part == Part::petal ? 2.478 : f.is_hooked ? 1.186 : 1;
}

double widthOf(const Orchid& f, Part part) {
  if (part == Part::lip) return f.is_star ? 0.211 : f.is_spider ? 0.313 : 0.43;
  if (f.is_spider || f.is_star) return 0.098;
  if (f.is_tailed) return 0.672;
  if (f.is_slipper && part == Part::petal) return f.is_ribbon ? 0.087 : 0.286;
  return f.is_hooked ? 0.153 : 0.223;
}

// Spots and streaks.
Colour patternOf(const Orchid& f, Part part, double t, double x, const Colour& c) {
  const bool is_lip = part == Part::lip;
  if (f.is_tailed && !is_lip)
    return c.lerp(gold, 0.036 + 0.596 * pow(1 - t, 3) + 0.243 * pow(max(0.0, cos(x * 25 + t * 5)), 5));
  if (f.is_spider || f.is_hooked)
    return c.lerp(maroon, (t < 0.57 || is_lip) && sin(t * 30 + x * 5) * sin(x * 10 - t * 7) > 0.5 ? 0.918 : 0);
  return f.is_ribbon && part == Part::petal ? c.lerp(maroon, 0.672 * t) : c;
}

// Each axis faces out from its spray. The lip occupies the lower sector of the flower, independently of the pitch of
// its supporting stalk.
void addOrchid(Brush& b, const V3& at, double a, double r) {
  if (isPlanned(b.form)) return addOrchidFlower(b, at, polar(a, 1, 0.2).normalized(), r, planOf(b));
  const Orchid f{b.form};
  const V3 axis = polar(a, 1, f.is_tailed ? -0.137 : 0.249).normalized(), right = polar(a + PI / 2),
           vertical = right.cross(axis);
  const auto around = [&](double angle) { return vertical * cos(angle) + right * sin(angle); };
  constexpr double angles[] = {0, -2.346, 2.346, -1.423, 1.423, PI};
  constexpr Part parts[] = {Part::dorsal, Part::sepal, Part::sepal, Part::petal, Part::petal, Part::lip};
  for (int j = 0; j < 6; j++) {
    const Part part = parts[j];
    const bool is_lip = part == Part::lip, is_petal = part == Part::petal;
    if (f.is_slipper && (part == Part::sepal || is_lip)) continue;
    if (f.is_tailed && is_petal) continue;
    const V3 d = around(angles[j]);
    const V3 tip = b.blade(
        at, d, lengthOf(f, part) * r, (is_lip ? 0.584 : f.is_tailed ? 0.459 : f.is_hooked ? 0.672 : 0.143) * r,
        r * widthOf(f, part), is_lip && (f.is_spider || f.is_tailed || f.is_star) ? ivory : b.accent,
        {.rows = b.close ? 16 : 9, .cols = f.is_tailed ? 24 : b.close ? 10 : 6, .tile = 2,
         .arch = r * (is_lip ? -0.073 : 0.084), .fold = f.is_tailed ? 0.53 : 0.251,
         .twist = f.is_ribbon && is_petal ? 2.21 : f.is_spider ? 0.382 : 0.094,
         .power = f.is_spider ? 0.818 : 0.722, .flare = is_lip ? 0.574 : f.is_spider ? -1.38 : -0.039,
         .ripple = 0.019,
         .paint = [&](double t, double x, const Colour& c) { return patternOf(f, part, t, x, c); }, .axis = axis});
    if (f.is_tailed && !is_lip)
      b.blade(tip, d, r * 1.13, -0.196 * r, 0.038 * r, maroon, {.arch = 0.034 * r, .curve = r * 0.303, .axis = axis});
  }
  if (f.is_slipper || f.is_tailed) {
    const V3 pouch = at + vertical * (-r * 0.358) + axis * (r * 0.314);
    b.bead(pouch, 0.329 * r, 0.454 * r, f.is_slipper ? b.accent : ivory,
           {.axis = vertical, .rows = 9, .depth = 0.783, .paint = [](double t, double, const Colour& c, const V3&) {
              return c.lerp(gold, 0.584 * t * t * t);
            }});
    b.bead(pouch + axis * (0.225 * r) + vertical * (0.237 * r), 0.166 * r, 0.083 * r, maroon, {.axis = vertical});
  }
  for (const double angle : {2.39, -2.39})
    if (f.is_star)
      b.blade(at + axis * (0.334 * r) + vertical * (-0.54 * r), around(angle), 0.548 * r, 0.184 * r, r * 0.107, ivory,
              {.rows = 4, .cols = 2, .curve = 0.093 * r, .axis = axis});
  const V3 column = at + axis * (0.312 * r);
  b.stem(at, column, 0.107 * r, 0.087 * r, ivory);
  b.bead(column, 0.085 * r, 0.1 * r, ivory.lerp(gold, 0.4), {.axis = axis, .rows = 4, .cols = 6});
}

// Tall leafy canes with a flower on top.
void canes(Brush& b) {
  const bool is_medusa = b.form == "medusae";
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + i * golden, t = (i + 0.5) / b.count;
    const V3 at = polar(a, 0.078 * b.rng());
    const V3 tip = polar(a, 0.151 + 0.292 * t, (0.88 + 0.161 * b.random()) * (is_medusa ? 0.476 : 1));
    b.stem(at, tip, 0.011, 0.008, b.base);
    for (int j = 0; j < 9; j++)
      b.blade(at.lerp(tip, 0.176 + 0.096 * j), a + 0.947 + j * PI, is_medusa ? 0.212 : 0.276, 0.105, b.width, b.base,
              {.arch = 0.073, .fold = 0.346, .power = 0.714, .ripple = 0.096});
    addOrchid(b, tip, a, b.form == "sobralia" ? 0.11 : is_medusa ? 0.152 : 0.165);
  }
}

// How the flowers of a spray are arranged.
struct Spray {
  std::string_view form;
  int flowers;
  double size, rise, reach, arc;
};
constexpr Spray sprays[] = {
    {"vampira", 1, 0.192, -0.226, 0.393, 0.041},   {"maxima", 3, 0.158, 0.789, 0.46, 0.073},
    {"besseae", 2, 0.163, 0.937, 0.206, 0.033},    {"longifolium", 1, 0.134, 0.939, 0.278, 0.073},
    {"vexillaria", 4, 0.137, 0.689, 0.382, 0.109}, {"macrophylla", 1, 0.2, 0.5, 0.364, 0.054},
    {"caudata", 4, 0.129, 0.298, 0.584, 0.115},    {"arcuigera", 7, 0.104, 0.468, 0.694, 0.163},
    {"gongora", 11, 0.064, -0.776, 0.347, 0.108},
};

// Leaves, many of them on bulbs, and sprays that rise or hang.
void orchids(Brush& b) {
  const std::string_view f = b.form;
  const bool hangs = f == "gongora" || f == "vampira", is_falling = f == "caudata" || f == "longifolium";
  const bool is_maxima = f == "maxima";
  const bool has_bulbs = isOneOf(f, {"maxima", "macrophylla", "gongora", "caudata", "arcuigera"});
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + i * golden, t = (i + 0.5) / b.count;
    V3 at = polar(a, 0.078 * b.rng());
    if (has_bulbs) {
      const V3 end = polar(a, 0.133, is_maxima ? 0.294 : 0.165);
      b.bead(at.lerp(end, 0.5), b.width * 0.6, at.distanceTo(end) * 0.534, b.base.lerp(Colour("#8fa85c"), 0.4),
             {.axis = (end - at).normalized(), .rows = 6, .cols = 10,
              .shape = [](double, double q) { return 1 + 0.06 * cos(5 * q); }});
      at = end;
    }
    b.blade(at, a, (is_falling ? 0.614 : 0.462) * (0.978 - t * 0.552),
            (0.036 + 0.436 * t) * (hangs        ? 1.27
                                   : is_falling ? 0.541
                                                : 1),
            b.width, b.base,
            {.rows = 14, .cols = 8, .arch = is_falling ? 0.163 : 0.097, .twist = 0.312 * b.random(), .power = 0.549,
             .flare = has_bulbs ? 0.37 : -0.28, .ripple = has_bulbs ? 0.082 : 0.029});
  }
  const auto& [form, flowers, size, rise, reach, arc] = *std::ranges::find(sprays, f, &Spray::form);
  for (int j = 0; j < (f == "gongora" ? 2 : 3); j++) {
    const double a = b.phase + golden * j, h = rise * (1 + 0.143 * b.random());
    const auto path = [&](double t) {
      return polar(a, reach * (hangs ? sin(t * 1.52) : pow(t, 1.54)), t * h + arc * sin(PI * t));
    };
    b.sweep(path, 0.008, b.base, {.rows = 13, .cols = 6});
    for (int i = 0; i < flowers; i++) {
      const V3 from = path(1 - (is_maxima ? 0.9 : 0.647) * i / flowers);
      const double turned = (i % 2 ? 0.826 : -0.586) * (is_maxima ? 1.5 : 1);
      const double facing = f == "vampira" ? a : a + (0.21 * b.random() + turned);
      const V3 tip = from + polar(facing, size * 0.638, (hangs ? -0.36 : 0.25) * size);
      b.stem(from, tip, 0.006, 0.004, b.base);
      addOrchid(b, tip, facing, size * (1 - 0.219 * i / flowers));
    }
  }
}

}  // namespace

Form ecuadorOrchidForm(const Row& nature) {
  const std::string_view f = nature.text("form");
  if (isOneOf(f, {"sobralia", "nocturnum", "medusae"})) return canes;
  return std::ranges::find(sprays, f, &Spray::form) != std::end(sprays) ? orchids : nullptr;
}

}  // namespace treegen
