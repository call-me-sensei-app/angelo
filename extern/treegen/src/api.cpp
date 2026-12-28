// The functions of treegen.h. Each one checks what it is given and turns errors into codes.
#include <treegen/treegen.h>

#include <cstring>
#include <new>
#include <span>
#include <stdexcept>

#include "bands.hpp"
#include "plant.hpp"
#include "table.hpp"

using namespace treegen;

struct tg_recipe {
  Recipe recipe;
};

// Pictures are kept with their smaller copies right behind them.
struct tg_plant {
  struct Image {
    explicit Image(Picture picture) : size(uint32_t(picture.size)), levels(uint32_t(picture.smaller.size())), texels(std::move(picture.texels)) {
      for (const auto& level : picture.smaller) texels.insert(texels.end(), level.begin(), level.end());
    }
    tg_image view() const { return {size ? texels.data() : nullptr, size, size, levels}; }
    uint32_t size, levels;
    std::vector<uint8_t> texels;
  };
  struct Part {
    Mesh mesh;
    Image colour, normal, orm;
    bool is_leaf;
  };
  explicit tg_plant(Plant plant) {
    for (auto& part : plant)
      parts.push_back({std::move(part.mesh), Image(std::move(part.maps.albedo)), Image(std::move(part.maps.normal)), Image(std::move(part.maps.orm)), part.is_leaf});
  }
  std::vector<Part> parts;
};

namespace {

thread_local std::string last_error;

struct NotFound : std::runtime_error {
  using runtime_error::runtime_error;
};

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
  } catch (const NotFound& error) {
    return fail(TG_ERROR_NOT_FOUND, error.what());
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

template <typename T>
void write(T* to, const T& from) {
  const uint32_t size = to->size;
  if (size < sizeof(uint32_t)) throw std::invalid_argument("A structure does not say its size");
  std::memcpy(to, &from, std::min<size_t>(size, sizeof(T)));
  to->size = size;
}

// All species. The table starts with the settings that trees have in common.
std::span<const std::string_view> allSpecies() { return std::span(tables::species()).subspan(1); }

constexpr const char* qualities[] = {"mobile", "balanced", "high"};

template <size_t n>
void copyText(char (&to)[n], std::string_view from) {
  if (from.size() >= n) throw std::invalid_argument("A text is too long");
  std::memcpy(to, from.data(), from.size());
  to[from.size()] = 0;
}

Ground readGround(const tg_ground* given) {
  need(given);
  tg_ground from{};
  if (given->size != sizeof(tg_ground)) throw std::invalid_argument("A structure does not say its size. Fill it with tg_ground_preset");
  std::memcpy(&from, given, sizeof from);
  if (from.quality >= std::size(qualities)) throw std::invalid_argument("There is no such quality of turf");
  if (!(from.metres > 0)) throw std::invalid_argument("A piece of land needs a size");
  Ground ground;
  ground.quality = qualities[from.quality];
  ground.seed = from.seed;
  ground.size = from.metres;
  ground.density = from.density;
  ground.height = from.height;
  ground.width = from.width;
  ground.bend = from.bend;
  ground.patchiness = from.patchiness;
  ground.dryness = from.dryness;
  ground.variation = from.variation;
  const auto text = [](const auto& letters) { return std::string(letters, strnlen(letters, sizeof letters)); };
  ground.soil = text(from.soil);
  ground.green = text(from.green);
  ground.tips = text(from.tips);
  return ground;
}

}  // namespace

const char* tg_last_error(void) { return last_error.c_str(); }
uint32_t tg_version(void) { return TG_VERSION; }
void tg_set_threads_per_plant(uint32_t count) { threads_per_plant = count; }

uint32_t tg_species_count(void) { return uint32_t(allSpecies().size()); }

// Names are pieces of longer texts in the tables, so they need a zero at the end.
const char* tg_species_name(uint32_t number) {
  static const std::vector<std::string> names(allSpecies().begin(), allSpecies().end());
  return number < names.size() ? names[number].c_str() : nullptr;
}

const char* tg_species_kind(uint32_t number) {
  if (number >= allSpecies().size()) return nullptr;
  const std::string_view name = allSpecies()[number], asset = tables::recipes(name).text("asset");
  const std::string_view kind = !asset.empty() ? asset : plantKind(name);
  for (const char* known : {"shrub", "flower", "fern", "crop", "grass", "nature", "rock"})
    if (kind == known) return known;
  return "tree";
}

tg_result tg_recipe_create(const char* species, tg_recipe** out) {
  return guard([&] {
    need(species, out);
    if (!tables::recipes(species)) throw NotFound("There is no species called " + std::string(species));
    *out = new tg_recipe{recipeOf(species)};
  });
}

tg_result tg_recipe_copy(const tg_recipe* recipe, tg_recipe** out) {
  return guard([&] {
    need(recipe, out);
    *out = new tg_recipe(*recipe);
  });
}

void tg_recipe_destroy(tg_recipe* recipe) { delete recipe; }

tg_result tg_recipe_set_number(tg_recipe* recipe, const char* setting, double value) {
  return guard([&] {
    need(recipe, setting);
    change(recipe->recipe, setting, value);
  });
}

tg_result tg_recipe_set_text(tg_recipe* recipe, const char* setting, const char* value) {
  return guard([&] {
    need(recipe, setting, value);
    change(recipe->recipe, setting, std::string_view(value));
  });
}

tg_result tg_recipe_get_number(const tg_recipe* recipe, const char* setting, double* value) {
  return guard([&] {
    need(recipe, setting, value);
    const std::optional<double> found = numberOf(recipe->recipe, setting);
    if (!found) throw NotFound("There is no number called " + std::string(setting));
    *value = *found;
  });
}

tg_result tg_recipe_get_text(const tg_recipe* recipe, const char* setting, const char** value) {
  return guard([&] {
    need(recipe, setting, value);
    const std::string* found = textOf(recipe->recipe, setting);
    if (!found || found->empty()) throw NotFound("There is no text called " + std::string(setting));
    *value = found->c_str();
  });
}

tg_result tg_grow(const tg_recipe* recipe, tg_plant** out) {
  return guard([&] {
    need(recipe, out);
    *out = new tg_plant(grow(recipe->recipe));
  });
}

void tg_plant_destroy(tg_plant* plant) { delete plant; }

uint32_t tg_plant_part_count(const tg_plant* plant) { return plant ? uint32_t(plant->parts.size()) : 0; }

tg_result tg_plant_part(const tg_plant* plant, uint32_t number, tg_part* out) {
  return guard([&] {
    need(plant, out);
    if (number >= plant->parts.size()) throw NotFound("The plant has no such part");
    const tg_plant::Part& from = plant->parts[number];
    tg_part part{};
    part.is_leaf = from.is_leaf;
    part.vertex_count = uint32_t(from.mesh.corners());
    part.index_count = uint32_t(from.mesh.index.size());
    part.positions = from.mesh.positions.data();
    part.normals = from.mesh.normals.data();
    part.colours = from.mesh.colours.data();
    part.uvs = from.mesh.uvs.data();
    part.indices = from.mesh.index.data();
    part.colour = from.colour.view();
    part.normal = from.normal.view();
    part.orm = from.orm.view();
    write(out, part);
  });
}

tg_result tg_ground_preset(const char* name, tg_ground* out) {
  return guard([&] {
    need(name, out);
    const Ground ground = groundOf(name);
    tg_ground preset{};
    preset.quality = TG_TURF_BALANCED;
    preset.seed = ground.seed;
    preset.metres = ground.size;
    preset.density = ground.density;
    preset.height = ground.height;
    preset.width = ground.width;
    preset.bend = ground.bend;
    preset.patchiness = ground.patchiness;
    preset.dryness = ground.dryness;
    preset.variation = ground.variation;
    copyText(preset.soil, ground.soil);
    copyText(preset.green, ground.green);
    copyText(preset.tips, ground.tips);
    write(out, preset);
  });
}

tg_result tg_grow_turf(const tg_ground* ground, uint32_t is_round, tg_plant** out) {
  return guard([&] {
    need(out);
    Plant plant(1);
    plant[0].mesh = growGrass(readGround(ground), is_round != 0);
    plant[0].is_leaf = true;
    *out = new tg_plant(std::move(plant));
  });
}

tg_result tg_paint_soil(const tg_ground* ground, uint32_t texels, tg_plant** out) {
  return guard([&] {
    need(out);
    if (texels < 16 || texels > 8192 || (texels & (texels - 1))) throw std::invalid_argument("Pictures are 16 to 8192 texels wide, a power of two");
    Plant plant(1);
    plant[0].maps = paintGround(readGround(ground), int(texels));
    *out = new tg_plant(std::move(plant));
  });
}
