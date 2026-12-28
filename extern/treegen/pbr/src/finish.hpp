// Materials from painted pictures (finish.cpp) and from a spectrum of waves (water.cpp).
#pragma once
#include <string_view>
#include <vector>

#include "material.hpp"

namespace treegen::pbr {

// The pictures of a part as treegen.h gives them.
struct Painted {
  uint32_t size = 0;
  const uint8_t* colour = nullptr;  // sRGB, alpha cuts
  const uint8_t* normal = nullptr;
  const uint8_t* orm = nullptr;     // occlusion, roughness, metal, height
  std::vector<std::vector<uint8_t>> alpha_levels;  // levels that TreeGen made for leaves, from the second one on
};

Material finish(const Painted& painted, tg_pbr_surface surface, const tg_pbr_options& options, std::string_view soil = {});

Material makeWater(const tg_pbr_water_desc& desc);

}  // namespace treegen::pbr
