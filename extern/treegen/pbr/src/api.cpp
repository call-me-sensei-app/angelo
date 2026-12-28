// The C interface of the module, pbr.h: guards every call as api.cpp of TreeGen does, and owns what it hands out.
#include <cstring>
#include <memory>
#include <new>
#include <stdexcept>
#include <string>

#include "finish.hpp"

using namespace treegen::pbr;

namespace {

thread_local std::string last_error;

template <typename Work>
tg_result guard(Work&& work) noexcept {
  const auto fail = [](tg_result code, const char* text) {
    last_error = text;
    return code;
  };
  try {
    work();
    last_error.clear();
    return TG_OK;
  } catch (const std::invalid_argument& error) {
    return fail(TG_ERROR_ARGUMENT, error.what());
  } catch (const std::bad_alloc&) {
    return fail(TG_ERROR_MEMORY, "Out of memory");
  } catch (const std::exception& error) {
    return fail(TG_ERROR_INTERNAL, error.what());
  }
}

void need(auto*... pointers) {
  if (!(... && pointers)) throw std::invalid_argument("A pointer is missing");
}

// Reads a structure that says its size, so that programs built with an older header still work.
template <typename T>
T readSized(const T* given) {
  T value{};
  if (!given) {
    value.size = sizeof(T);
    return value;
  }
  if (given->size < sizeof(uint32_t)) throw std::invalid_argument("A structure does not say its size");
  std::memcpy(&value, given, std::min<size_t>(given->size, sizeof(T)));
  return value;
}

// What a program receives: the public structure first, the bytes behind it.
struct Owned {
  tg_pbr_material material{};
  Encoded encoded;
};

tg_pbr_material* handOut(Material&& made, uint32_t resolution, uint32_t encoding) {
  if (encoding > TG_PBR_BLOCKS) throw std::invalid_argument("No such encoding");
  auto owned = std::make_unique<Owned>();
  tg_pbr_material& out = owned->material;
  out.size = sizeof out;
  out.surface = made.surface;
  out.specular = made.specular;
  out.ior = made.ior;
  owned->encoded = finishLevels(std::move(made), resolution, encoding == TG_PBR_BLOCKS);
  const Encoded& e = owned->encoded;
  tg_pbr_map* maps[4] = {&out.base_colour, &out.normal, &out.mask, &out.scatter};
  for (int i = 0; i < 4; i++) *maps[i] = {e.maps[i].data(), e.size, e.size, e.levels, e.formats[i], e.maps[i].size()};
  return &owned.release()->material;
}

Painted paintedOf(const tg_part& part) {
  Painted painted;
  painted.size = part.colour.width;
  if (part.colour.width != part.colour.height || part.normal.width != part.colour.width ||
      part.orm.width != part.colour.width)
    throw std::invalid_argument("The pictures of the part differ in size");
  painted.colour = part.colour.texels;
  painted.normal = part.normal.texels;
  painted.orm = part.orm.texels;
  // TreeGen keeps its own smaller pictures of leaves right behind the first one.
  size_t offset = size_t(part.colour.width) * part.colour.width * 4;
  uint32_t width = part.colour.width;
  for (uint32_t level = 0; level < part.colour.levels; level++) {
    width = std::max(1u, width / 2);
    const size_t bytes = size_t(width) * width * 4;
    painted.alpha_levels.emplace_back(part.colour.texels + offset, part.colour.texels + offset + bytes);
    offset += bytes;
  }
  return painted;
}

}  // namespace

const char* tg_pbr_last_error(void) { return last_error.c_str(); }

void tg_pbr_set_threads_per_material(uint32_t count) { threads_per_material = count; }

tg_result tg_pbr_from_part(const tg_part* part, const tg_pbr_options* options, tg_pbr_material** out) {
  return guard([&] {
    need(part, out);
    *out = nullptr;
    const tg_pbr_options chosen = readSized(options);
    if (chosen.surface > TG_PBR_WATER) throw std::invalid_argument("No such surface");
    if (chosen.surface == TG_PBR_WATER) throw std::invalid_argument("Water is made by tg_pbr_water");
    const auto surface = chosen.surface == TG_PBR_AUTO ? (part->is_leaf ? TG_PBR_LEAF : TG_PBR_BARK)
                                                       : tg_pbr_surface(chosen.surface);
    *out = handOut(finish(paintedOf(*part), surface, chosen), chosen.resolution, chosen.encoding);
  });
}

tg_result tg_pbr_soil(const tg_ground* ground, uint32_t texels, const tg_pbr_options* options, tg_pbr_material** out) {
  return guard([&] {
    need(ground, out);
    *out = nullptr;
    tg_plant* soil = nullptr;
    if (tg_paint_soil(ground, texels, &soil) != TG_OK) throw std::invalid_argument(tg_last_error());
    const std::unique_ptr<tg_plant, decltype(&tg_plant_destroy)> keep(soil, tg_plant_destroy);
    tg_part part = TG_INIT(tg_part);
    if (tg_plant_part(soil, 0, &part) != TG_OK) throw std::runtime_error(tg_last_error());
    tg_pbr_options chosen = readSized(options);
    chosen.surface = TG_PBR_SOIL;
    *out = handOut(finish(paintedOf(part), TG_PBR_SOIL, chosen, ground->soil), chosen.resolution, chosen.encoding);
  });
}

tg_result tg_pbr_water_preset(tg_pbr_water_desc* desc) {
  return guard([&] {
    need(desc);
    tg_pbr_water_desc preset{};
    preset.size = sizeof preset;
    preset.texels = 1024;
    preset.metres = 32;
    preset.wind = 7;
    preset.direction = 0.6;
    preset.choppiness = 1;
    preset.seed = 1;
    const uint32_t size = desc->size;
    if (size < sizeof(uint32_t)) throw std::invalid_argument("A structure does not say its size");
    std::memcpy(desc, &preset, std::min<size_t>(size, sizeof preset));
    desc->size = size;
  });
}

tg_result tg_pbr_water(const tg_pbr_water_desc* desc, tg_pbr_material** out) {
  return guard([&] {
    need(desc, out);
    *out = nullptr;
    const tg_pbr_water_desc chosen = readSized(desc);
    *out = handOut(makeWater(chosen), 0, chosen.encoding);
  });
}

void tg_pbr_destroy(tg_pbr_material* material) {
  // The public structure is the first member, so the pointer is the owner's too.
  delete reinterpret_cast<Owned*>(material);
}
