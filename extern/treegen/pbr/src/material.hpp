// A material while it is made: four maps of four floats a texel at their widest level, and how they become the
// levels that a program receives, as bytes or as compressed blocks. One level is held at a time, so that a material
// of 2048 texels needs a few hundred megabytes at most while it is finished.
// Not ported from the JavaScript version; this module has no counterpart there.
#pragma once
#include <cstdint>
#include <vector>

#include "treegen/pbr.h"

namespace treegen::pbr {

struct Layer {
  int size = 0;
  std::vector<float> values;  // four a texel, row by row

  explicit Layer(int n = 0) : size(n), values(size_t(n) * n * 4) {}
  float* at(int x, int y) { return &values[(size_t(y) * size + x) * 4]; }
  const float* at(int x, int y) const { return &values[(size_t(y) * size + x) * 4]; }
};

// The widest level of a material. While levels are made, the maps hold sums that average well:
//   colour   linear red, green, blue, and alpha
//   normal   the mean of unit normals, which grows shorter where they disagree
//   mask     roughness squared twice (the variance of slopes it stands for), occlusion, metal, height
//   scatter  linear red, green, blue, and amount
struct Material {
  explicit Material(int n) : colour(n), normal(n), mask(n), scatter(n) {}

  tg_pbr_surface surface = TG_PBR_BARK;
  Layer colour, normal, mask, scatter;
  bool has_alpha = false;  // leaves: alpha cuts, so its coverage is kept from level to level
  float specular = 0.04f, ior = 1.5f;
  // Alpha that TreeGen made for the smaller levels of leaves itself, to keep thin needles: used as it is.
  std::vector<std::vector<uint8_t>> alpha_levels;
};

// Every map with all its levels from the one `resolution` wide (0: the widest) down to one texel.
struct Encoded {
  std::vector<uint8_t> maps[4];
  uint32_t formats[4] = {};  // TG_PBR_FORMAT_...
  uint32_t size = 0, levels = 0;
};

// Makes the smaller levels one after the other and writes each as soon as it is made, as bytes or as blocks.
Encoded finishLevels(Material&& material, uint32_t resolution, bool blocks);

// Calls work(from, to) for bands of rows on the cores this module may use.
void inBands(int rows, const auto& work);

float toLinear(uint8_t byte);
uint8_t linearToByte(float value);  // sRGB
uint8_t unitToByte(float value);    // 0 to 1
inline float luminance(const float* c) { return 0.2126f * c[0] + 0.7152f * c[1] + 0.0722f * c[2]; }

}  // namespace treegen::pbr

#include <algorithm>
#include <atomic>
#include <future>
#include <thread>

namespace treegen::pbr {

// How many threads a single material may use. Zero means as many as there are cores.
inline std::atomic<unsigned> threads_per_material = 0;

void inBands(int rows, const auto& work) {
  const unsigned chosen = threads_per_material;
  const int cores = int(chosen ? chosen : std::max(1u, std::thread::hardware_concurrency()));
  const int bands = std::clamp(rows / 32, 1, cores);
  const auto start = [&](int band) { return int(int64_t(rows) * band / bands); };
  std::vector<std::future<void>> others;
  for (int band = 1; band < bands; band++)
    others.push_back(std::async(std::launch::async, [&, band] { work(start(band), start(band + 1)); }));
  work(0, start(1));
  for (auto& other : others) other.get();
}

}  // namespace treegen::pbr
