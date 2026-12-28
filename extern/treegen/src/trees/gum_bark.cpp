// The smooth bark of gum trees, shed in sheets. Ported from plants/gum-bark.js.
#include "bark_patterns.hpp"

namespace treegen {

using std::abs, std::cos, std::floor, std::max, std::min, std::sin;

static constexpr GumSkin skins[] = {
    {"River Red Gum", "spotted", "sheet", 6, 3, 0.41, 0.132, 0.132},
    {"Blakely’s Red Gum", "spotted", "sheet", 6, 3, 0.42, 0.077, 0.136},
    {"Snow Gum", "spotted", "sheet", 7, 2, 0.44, 0.015, 0.09},
    {"Sydney Red Gum", "spotted", "sheet", 5, 4, 0.4, 0.07, 0.12},
    {"Spotted Gum", "spotted", "spots", 12, 7, 0.2, 0.02, 0.06},
    {"Ghost Gum", "spotted", "powder", 5, 2, 0.06, 0.017, 0.028},
    {"Scribbly Gum", "scribbly", "gallery", 6, 4, 0.16, 0.025, 0.06},
    {"Mountain Grey Gum", "spotted", "sheet", 6, 3, 0.42, 0.077, 0.136},
    {"Sugar Gum", "lace", "sheet", 6, 3, 0.5, 0.1, 0.15},
    {"Karri", "spotted", "sheet", 4, 2, 0.42, 0.164, 0.14},
    {"Salmon Gum", "satin", "sheet", 5, 2, 0.24, 0.05, 0.075},
    {"Lemon-scented Gum", "smooth", "sheet", 5, 3, 0.19, 0.065, 0.07},
    {"Mountain Gum", "smooth", "sheet", 5, 3, 0.19, 0.065, 0.07},
    {"Yellow Gum", "smooth", "sheet", 5, 3, 0.19, 0.065, 0.07},
    {"Wandoo", "smooth", "sheet", 6, 3, 0.3, 0.095, 0.078},
    {"Forest Red Gum", "mottled", "sheet", 6, 3, 0.47, 0.115, 0.126},
};

const GumSkin* gumSkin(std::string_view type, std::string_view species) {
  const auto skin = std::ranges::find(skins, species, &GumSkin::species);
  return skin != std::end(skins) && skin->type == type ? skin : nullptr;
}

// The trails of moth larvae, which turn back and forth as they tunnel: each scribble is one unbroken zigzag that
// wanders in its own direction. The picture that they are drawn on repeats on all sides.
constexpr int trail_size = 1024;
static std::vector<float> drawGalleries(double seed) {
  Random random(seed);
  std::vector<float> mask(size_t(trail_size) * trail_size);
  for (int i = 0; i < 34; i++) {
    double x = random() * trail_size, y = random() * trail_size, heading = random() * 2 * PI;
    const double turn = (random() - 0.5) * 0.004, wave = 26 + 34 * random(), sweep = 0.75 + 0.5 * random();
    const double length = 380 + 620 * random(), phase = random() * 6.28;
    for (double s = 0; s < length; s += 0.7) {
      heading += turn + (random() - 0.5) * 0.09;
      // The swings open out as the larva grows.
      const double swing = sweep * (0.5 + s / length) * sin(s / wave * 2 * PI + phase + 2 * sin(s / 71));
      x += 0.7 * cos(heading + swing * 1.3);
      y += 0.7 * sin(heading + swing * 1.3);
      const double radius = 1 + 0.7 * s / length;
      const int a = int(floor(x)), b = int(floor(y));
      for (int j = b - 2; j <= b + 2; j++)
        for (int k = a - 2; k <= a + 2; k++) {
          const double ink = clamp(radius + 0.5 - std::hypot(k + 0.5 - x, j + 0.5 - y));
          float& texel = mask[size_t(j & (trail_size - 1)) * trail_size + size_t(k & (trail_size - 1))];
          if (ink > texel) texel = float(ink);
        }
    }
  }
  return mask;
}

BarkPattern gumBark(const GumSkin& skin, const BarkKind& kind, const Noise& noise) {
  const int across = kind.period(skin.across), along = kind.period(skin.along);
  const int seam_rows = max(2, int(rounded(along / 2.0)));
  const bool has_sheets = skin.style == "sheet", has_spots = skin.style == "spots", has_powder = skin.style == "powder";
  std::vector<float> trails;
  if (skin.style == "gallery") trails = drawGalleries(kind.seed + 5167);
  return [=, trails = std::move(trails), &noise, contrast = skin.contrast,
          depth = kind.groove_depth](BarkSample& s, double u, double v) {
    const double x = u + 0.058 * s.drift + 0.018 * s.grain + 0.008 * s.chip;
    const double y = v + 0.074 * s.grain + 0.028 * s.chip;
    const double breakup = eased(0.46 + 1.23 * s.drift + 0.24 * s.grain);
    const double broad = noise.noise(x, y, across, along);
    const double broad_share = 0.64 - 0.3 * breakup, small_share = 0.36 + 0.3 * breakup;
    const double age = broad_share * broad + small_share * noise.noise(x, y, across * 2, along * 2) + 0.052 * s.chip +
                       0.024 * s.grit;
    const double band =
        0.41 * eased((age - 0.33) * 19) + 0.38 * eased((age - 0.55) * 23) + 0.21 * eased((age - 0.71) * 26);
    const double peel = min({abs(age - 0.35), abs(age - 0.57), abs(age - 0.73)});
    const double edge = eased(1 - 30 * peel) * eased(0.7 + 0.9 * s.grain + 0.75 * s.chip);
    double ribbon = 0, lip = 0, spot = 0, powder = 0;
    if (has_sheets) {
      const double seam = noise.noise(x, y, across * 4, seam_rows) + 0.13 * s.grain;
      ribbon = eased((seam - 0.72) * 12) * eased(0.75 + 1.5 * s.drift);
      lip = ribbon * eased(1 - abs(seam - 0.78) * 17);
    }
    // Old grey bark clings to the pale new skin in separate, upright flakes.
    if (has_spots) {
      const double flakes = 0.62 * broad + 0.38 * noise.noise(x, y, across * 3, along * 3);
      spot = eased((flakes + 0.06 * s.chip - 0.57) * 26);
    }
    if (has_powder) powder = eased(0.52 + 0.74 * s.chip + 0.58 * s.grit + 0.3 * s.drift);
    if (!trails.empty()) {
      const auto texel = [](double t) { return size_t((t - floor(t)) * trail_size); };
      s.ink = trails[texel(v) * trail_size + texel(u)];
    }
    s.groove = contrast * (edge * 0.26 + 0.21 * ribbon) + 0.1 * s.ink;
    const double layers = 0.081 * band + 0.086 * edge + 0.17 * lip - 0.038 * ribbon;
    s.relief = s.scar + depth * (0.029 * s.drift + 0.016 * s.grain + contrast * layers - 0.015 * s.ink + 0.05 * spot +
                                 0.021 * powder);
    s.stain = contrast * (band - 0.5 - 0.1 * edge - 0.12 * ribbon) - 0.3 * s.ink - 0.44 * spot + 0.043 * powder;
    s.fleck = has_spots ? spot : band;
    s.peel_roughness = 0.13 * band + 0.12 * powder + 0.046 * ribbon;
  };
}

}  // namespace treegen
