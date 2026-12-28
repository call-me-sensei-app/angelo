// Materials from the pictures that TreeGen paints: shade taken out of the colour, colour and roughness held to what
// real surfaces of the kind measure, light through leaves, and soils that darken when wet.
#include "finish.hpp"

#include <cmath>
#include <stdexcept>
#include <string_view>

namespace treegen::pbr {

namespace {

// What real surfaces of each kind reflect, as linear luminance of albedo, and how rough they are.
struct Range {
  float darkest, brightest;
  float smoothest, roughest;
};

Range rangeOf(tg_pbr_surface surface) {
  switch (surface) {
    // Green leaves reflect 5 to 15 percent of visible light, peaking near 20 percent in green; dry and
    // pale ones a little more (leaf spectra, e.g. the LOPEX dataset).
    case TG_PBR_LEAF: return {0.02f, 0.25f, 0.28f, 0.8f};
    case TG_PBR_STONE: return {0.03f, 0.6f, 0.45f, 0.95f};
    case TG_PBR_SOIL: return {0.03f, 0.7f, 0.7f, 1.0f};
    case TG_PBR_WATER: return {0.0f, 1.0f, 0.02f, 0.2f};
    default: return {0.03f, 0.5f, 0.6f, 0.98f};
  }
}

// How much water a soil holds in its pores, and so how much darker it turns when wet (Lekner and Dorf 1988).
float porosityOf(std::string_view soil) {
  if (soil == "sand") return 0.6f;
  if (soil == "loam") return 0.5f;
  if (soil == "clay") return 0.45f;
  if (soil == "gravel") return 0.3f;
  if (soil == "litter") return 0.55f;
  if (soil == "mud") return 0.15f;  // wet already
  return 0.45f;
}

bool isPowerOfTwo(uint32_t n) { return n && !(n & (n - 1)); }

}  // namespace

Material finish(const Painted& painted, tg_pbr_surface surface, const tg_pbr_options& options, std::string_view soil) {
  const int n = int(painted.size);
  if (!isPowerOfTwo(painted.size)) throw std::invalid_argument("Pictures have to be a power of two wide");
  if (!painted.colour || !painted.normal || !painted.orm) throw std::invalid_argument("The part has no pictures");
  if (options.resolution && (!isPowerOfTwo(options.resolution) || options.resolution > painted.size))
    throw std::invalid_argument("The resolution has to be a power of two no larger than the pictures");

  Material material(n);
  material.surface = surface;
  material.has_alpha = surface == TG_PBR_LEAF;
  const Range range = rangeOf(surface);
  const float roughness_scale = options.roughness > 0 ? options.roughness : 1.0f;
  const float delight = options.delight < 0 ? 0.0f : options.delight > 0 ? std::min(options.delight, 1.0f) : 1.0f;
  const size_t texels = size_t(n) * n;

  // How strongly painted shade follows occlusion: the slope of log brightness over log occlusion, over the texels
  // that are kept. A colour without painted shade gives zero, and nothing is taken out.
  double sx = 0, sy = 0, sxx = 0, sxy = 0, count = 0;
  for (size_t i = 0; i < texels; i++) {
    if (painted.colour[i * 4 + 3] < 128) continue;
    const float c[3] = {toLinear(painted.colour[i * 4]), toLinear(painted.colour[i * 4 + 1]), toLinear(painted.colour[i * 4 + 2])};
    const double x = std::log(std::max(painted.orm[i * 4] / 255.0, 0.05)), y = std::log(std::max(double(luminance(c)), 1e-4));
    sx += x, sy += y, sxx += x * x, sxy += x * y, count++;
  }
  const double variance = count > 1 ? sxx / count - (sx / count) * (sx / count) : 0;
  const double follows = variance > 1e-5 ? std::clamp((sxy / count - sx / count * sy / count) / variance, 0.0, 1.0) : 0;
  const float shade = float(follows) * delight;

  // Leaves are thinner where they carry no veins: the painted height stands for thickness.
  float tallest = 1e-3f;
  for (size_t i = 0; i < texels; i++) tallest = std::max(tallest, painted.orm[i * 4 + 3] / 255.0f);

  const float porosity = porosityOf(soil);
  inBands(n, [&](int from, int to) {
    for (size_t i = size_t(from) * n; i < size_t(to) * n; i++) {
      const uint8_t* pc = &painted.colour[i * 4];
      const uint8_t* pn = &painted.normal[i * 4];
      const uint8_t* po = &painted.orm[i * 4];
      const float occlusion = std::max(po[0] / 255.0f, 0.05f);
      float* c = &material.colour.values[i * 4];
      for (int k = 0; k < 3; k++) c[k] = toLinear(pc[k]) / std::pow(occlusion, shade);
      c[3] = pc[3] / 255.0f;
      // Brighter or darker than such a surface can be: scaled back, keeping its hue.
      const float l = luminance(c);
      const float target = std::clamp(l, range.darkest, range.brightest);
      if (l > 1e-6f)
        for (int k = 0; k < 3; k++) c[k] = std::min(1.0f, c[k] * target / l);
      else
        for (int k = 0; k < 3; k++) c[k] = range.darkest;

      float* v = &material.normal.values[i * 4];
      float x = pn[0] / 127.5f - 1, y = pn[1] / 127.5f - 1, z = pn[2] / 127.5f - 1;
      const float length = std::sqrt(x * x + y * y + z * z);
      if (length < 1e-4f || z <= 0) x = 0, y = 0, z = 1;
      else x /= length, y /= length, z /= length;
      v[0] = x, v[1] = y, v[2] = z, v[3] = 0;

      float* m = &material.mask.values[i * 4];
      const float rough = std::clamp(po[1] / 255.0f * roughness_scale, range.smoothest, range.roughest);
      m[0] = rough * rough * rough * rough;  // averaged as the variance of slopes, see Material
      m[1] = po[0] / 255.0f;
      m[2] = po[2] / 255.0f;
      m[3] = po[3] / 255.0f;

      float* s = &material.scatter.values[i * 4];
      if (surface == TG_PBR_LEAF) {
        // Light through a leaf is more saturated and brighter than light off it, and weaker over veins.
        const float lc = luminance(c);
        // Leaves pass about as much light as they reflect, deeper in colour.
        for (int k = 0; k < 3; k++) s[k] = std::clamp((lc + (c[k] - lc) * 1.4f) * 1.25f, 0.0f, 1.0f);
        s[3] = 0.55f * (1 - 0.7f * m[3] / tallest);
      } else if (surface == TG_PBR_SOIL) {
        // Water fills the pores, more of it in hollows: darker, and a little more saturated.
        const float hold = std::clamp(porosity * (1.25f - 0.5f * m[3]), 0.0f, 1.0f);
        const float lc = luminance(c);
        for (int k = 0; k < 3; k++) s[k] = std::max(0.0f, (lc + (c[k] - lc) * 1.2f) * (1 - 0.75f * hold));
        s[3] = hold;
      } else {
        s[0] = s[1] = s[2] = s[3] = 0;
      }
    }
  });

  material.alpha_levels = painted.alpha_levels;
  return material;
}

}  // namespace treegen::pbr
