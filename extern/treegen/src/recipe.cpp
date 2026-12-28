#include "recipe.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <span>
#include <stdexcept>

#include "table.hpp"

namespace treegen {

namespace {

using Field = std::variant<double Recipe::*, std::optional<double> Recipe::*, std::string Recipe::*, bool Recipe::*>;
struct Named {
  std::string_view name;
  Field field;
};

constexpr Named fields[] = {
    {"species", &Recipe::species},
    {"asset", &Recipe::asset},
    {"detail", &Recipe::detail},
    {"seed", &Recipe::seed},
    {"resolution", &Recipe::resolution},
    {"barkResolution", &Recipe::bark_resolution},
    {"heightMode", &Recipe::height_mode},
    {"habit", &Recipe::habit},
    {"variant", &Recipe::variant},
    {"height", &Recipe::height},
    {"radius", &Recipe::radius},
    {"lean", &Recipe::lean},
    {"bend", &Recipe::bend},
    {"spread", &Recipe::spread},
    {"lift", &Recipe::lift},
    {"twist", &Recipe::twist},
    {"droop", &Recipe::droop},
    {"curveRes", &Recipe::curve_res},
    {"ringRes", &Recipe::ring_res},
    {"trunkNoise", &Recipe::trunk_noise},
    {"trunkNoiseScale", &Recipe::trunk_noise_scale},
    {"trunkSmooth", &Recipe::trunk_smooth},
    {"flare", &Recipe::flare},
    {"surfaceRoots", &Recipe::surface_roots},
    {"irregularity", &Recipe::irregularity},
    {"branches", &Recipe::branches},
    {"forks", &Recipe::forks},
    {"start", &Recipe::start},
    {"tipRadius", &Recipe::tip_radius},
    {"density", &Recipe::density},
    {"stemCount", &Recipe::stem_count},
    {"stemThickness", &Recipe::stem_thickness},
    {"branchCount", &Recipe::branch_count},
    {"subBranches", &Recipe::sub_branches},
    {"bladeCount", &Recipe::blade_count},
    {"bladeScale", &Recipe::blade_scale},
    {"coastalExposure", &Recipe::coastal_exposure},
    {"windAngle", &Recipe::wind_angle},
    {"frondWidth", &Recipe::frond_width},
    {"frondArch", &Recipe::frond_arch},
    {"unfurl", &Recipe::unfurl},
    {"planes", &Recipe::planes},
    {"prairieMesh", &Recipe::prairie_mesh},
    {"sterile", &Recipe::sterile},
    {"arching", &Recipe::arching},
    {"shape", &Recipe::shape},
    {"leafSize", &Recipe::leaf_size},
    {"leaf", &Recipe::leaf},
    {"tips", &Recipe::tips},
    {"variation", &Recipe::variation},
    {"veins", &Recipe::veins},
    {"spots", &Recipe::spots},
    {"leafWidth", &Recipe::leaf_width},
    {"leafBend", &Recipe::leaf_bend},
    {"leafRibs", &Recipe::leaf_ribs},
    {"leafTeeth", &Recipe::leaf_teeth},
    {"leafLobes", &Recipe::leaf_lobes},
    {"lobeDepth", &Recipe::lobe_depth},
    {"leafPairs", &Recipe::leaf_pairs},
    {"pinnae", &Recipe::pinnae},
    {"leafFingers", &Recipe::leaf_fingers},
    {"needleBundle", &Recipe::needle_bundle},
    {"needleRise", &Recipe::needle_rise},
    {"scaleRows", &Recipe::scale_rows},
    {"leafForm", &Recipe::leaf_form},
    {"margin", &Recipe::margin},
    {"venation", &Recipe::venation},
    {"arrangement", &Recipe::arrangement},
    {"terminalLeaf", &Recipe::terminal_leaf},
    {"leafSource", &Recipe::leaf_source},
    {"toothDepth", &Recipe::tooth_depth},
    {"asymmetry", &Recipe::asymmetry},
    {"apex", &Recipe::apex},
    {"basalNotch", &Recipe::basal_notch},
    {"splitTip", &Recipe::split_tip},
    {"taper", &Recipe::taper},
    {"veinWidth", &Recipe::vein_width},
    {"whorlSize", &Recipe::whorl_size},
    {"leafSpacing", &Recipe::leaf_spacing},
    {"leafCurl", &Recipe::leaf_curl},
    {"leafTwist", &Recipe::leaf_twist},
    {"leafFold", &Recipe::leaf_fold},
    {"leafCup", &Recipe::leaf_cup},
    {"leafAge", &Recipe::leaf_age},
    {"leafOpacity", &Recipe::leaf_opacity},
    {"leafRoughness", &Recipe::leaf_roughness},
    {"autumn", &Recipe::autumn},
    {"autumnColour", &Recipe::autumn_colour},
    {"underside", &Recipe::underside},
    {"undersideMix", &Recipe::underside_mix},
    {"transmission", &Recipe::transmission},
    {"organ", &Recipe::organ},
    {"organColour", &Recipe::organ_colour},
    {"organDensity", &Recipe::organ_density},
    {"organSize", &Recipe::organ_size},
    {"bark", &Recipe::bark},
    {"youngBark", &Recipe::young_bark},
    {"barkType", &Recipe::bark_type},
    {"barkSource", &Recipe::bark_source},
    {"barkScale", &Recipe::bark_scale},
    {"ridges", &Recipe::ridges},
    {"weathering", &Recipe::weathering},
    {"scars", &Recipe::scars},
    {"lichen", &Recipe::lichen},
    {"roughness", &Recipe::roughness},
    {"grooveScale", &Recipe::groove_scale},
    {"grooveDepth", &Recipe::groove_depth},
    {"grainLean", &Recipe::grain_lean},
    {"peelLift", &Recipe::peel_lift},
    {"peelAmount", &Recipe::peel_amount},
    {"barkTransition", &Recipe::bark_transition},
    {"twigSmooth", &Recipe::twig_smooth},
    {"pattern", &Recipe::pattern},
    {"matrix", &Recipe::matrix},
    {"mineral", &Recipe::mineral},
    {"width", &Recipe::width},
    {"depth", &Recipe::depth},
    {"roundness", &Recipe::roundness},
    {"fractures", &Recipe::fractures},
    {"layers", &Recipe::layers},
    {"pores", &Recipe::pores},
    {"grain", &Recipe::grain},
    {"relief", &Recipe::relief},
};

// Numbers that count something.
constexpr std::string_view whole[] = {"seed",       "branches",     "forks",     "leafRibs",  "leafTeeth",  "leafLobes",
                                      "leafPairs",  "pinnae",       "leafFingers", "needleBundle", "scaleRows", "whorlSize"};

const Field* fieldNamed(std::string_view name) {
  const auto found = std::ranges::find(fields, name, &Named::name);
  return found == std::end(fields) ? nullptr : &found->field;
}

void apply(Recipe& recipe, const Row& row) {
  for (const auto& [name, word, number, is_text] : row.cells()) {
    const Field* field = fieldNamed(name);
    if (!field) continue;
    if (const auto* text = std::get_if<std::string Recipe::*>(field)) recipe.*(*text) = word;
    else if (const auto* plain = std::get_if<double Recipe::*>(field)) recipe.*(*plain) = number;
    else if (const auto* maybe = std::get_if<std::optional<double> Recipe::*>(field)) recipe.*(*maybe) = number;
    else recipe.*std::get<bool Recipe::*>(*field) = number != 0;
  }
}

bool isColour(std::string_view word) {
  return word.size() == 7 && word[0] == '#' &&
         word.find_first_not_of("0123456789abcdefABCDEF", 1) == std::string_view::npos;
}

// The row of limits that a species falls under.
std::string_view limitsOf(const Recipe& recipe) {
  if (!recipe.asset.empty()) return recipe.asset;
  const std::string_view kind = plantKind(recipe.species);
  return kind.empty() ? "tree" : kind;
}

// What comes along with leaves or bark that are borrowed from another species.
constexpr std::string_view blade_settings[] = {
    "leafWidth", "leafBend",   "leafRibs",    "leafTeeth", "leafLobes",  "lobeDepth",  "leafPairs", "pinnae",
    "leafFingers", "needleBundle", "needleRise", "scaleRows", "leafForm", "margin",    "toothDepth", "asymmetry",
    "apex",      "basalNotch", "splitTip",    "taper",     "venation",   "veinWidth",  "arrangement", "whorlSize",
    "leafSpacing", "terminalLeaf", "leafCurl", "leafTwist", "leafFold",  "leafCup",    "leafAge",   "shape"};
constexpr std::string_view bark_settings[] = {"barkType",   "bark",        "barkScale",  "ridges",     "roughness",
                                              "grooveScale", "grooveDepth", "grainLean", "peelAmount", "peelLift",
                                              "weathering", "lichen",      "scars",      "barkTransition", "twigSmooth", "youngBark"};

void borrow(Recipe& recipe, std::string_view source, std::span<const std::string_view> settings) {
  const Recipe donor = recipeOf(source.empty() || source == "native" ? std::string_view(recipe.species) : source);
  for (const std::string_view name : settings)
    std::visit([&](auto field) { recipe.*field = donor.*field; }, *fieldNamed(name));
}

[[noreturn]] void refuse(std::string_view name) { throw std::invalid_argument("This cannot be set like that: " + std::string(name)); }

}  // namespace

Recipe recipeOf(std::string_view species) {
  const Row& row = tables::recipes(species);
  if (!row || species == "woody") throw std::invalid_argument("There is no species called " + std::string(species));
  Recipe recipe;
  if (row.has("woody")) apply(recipe, tables::recipes("woody"));
  apply(recipe, row);
  recipe.species = species;
  return recipe;
}

void change(Recipe& recipe, std::string_view name, double value) {
  const Field* field = fieldNamed(name);
  if (!field || !std::isfinite(value)) refuse(name);
  if (const auto* flag = std::get_if<bool Recipe::*>(field)) {
    recipe.*(*flag) = value != 0;
    return;
  }
  if (name == "resolution" || name == "barkResolution") {
    const bool is_tree = recipe.asset.empty() && !isCard(recipe.species);
    const bool is_power = value >= 128 && value <= 4096 && std::exp2(std::round(std::log2(value))) == value;
    if (!is_power && !(is_tree && value == 0)) refuse(name);
  }
  const Row& limits = tables::limits(limitsOf(recipe));
  if (std::ranges::find(whole, name) != std::end(whole)) value = std::floor(value + 0.5);
  const std::string low = std::string(name) + ".low", high = std::string(name) + ".high";
  if (limits.has(low)) value = std::clamp(value, limits.number(low), limits.number(high));
  if (const auto* plain = std::get_if<double Recipe::*>(field)) recipe.*(*plain) = value;
  else if (const auto* maybe = std::get_if<std::optional<double> Recipe::*>(field)) recipe.*(*maybe) = value;
  else refuse(name);
}

void change(Recipe& recipe, std::string_view name, std::string_view value) {
  const Field* field = fieldNamed(name);
  const auto* text = field ? std::get_if<std::string Recipe::*>(field) : nullptr;
  if (!text || name == "species" || name == "asset") refuse(name);
  const bool is_colour = isColour(recipe.*(*text));
  if (is_colour != isColour(value)) refuse(name);
  if (name == "leafSource") borrow(recipe, value, blade_settings);
  if (name == "barkSource") borrow(recipe, value, bark_settings);
  // Borrowed leaves keep the shape that they have.
  if (name == "shape" && !recipe.leaf_source.empty() && recipe.leaf_source != "native") return;
  recipe.*(*text) = value;
}

std::optional<double> numberOf(const Recipe& recipe, std::string_view name) {
  const Field* field = fieldNamed(name);
  if (!field) return {};
  if (const auto* plain = std::get_if<double Recipe::*>(field)) return recipe.*(*plain);
  if (const auto* maybe = std::get_if<std::optional<double> Recipe::*>(field)) return recipe.*(*maybe);
  if (const auto* flag = std::get_if<bool Recipe::*>(field)) return recipe.*(*flag);
  return {};
}

const std::string* textOf(const Recipe& recipe, std::string_view name) {
  const Field* field = fieldNamed(name);
  const auto* text = field ? std::get_if<std::string Recipe::*>(field) : nullptr;
  return text ? &(recipe.*(*text)) : nullptr;
}

std::string_view plantKind(std::string_view species) { return tables::plant_kind(species).text("value"); }

bool isCard(std::string_view species) {
  const std::string_view kind = plantKind(species);
  return !kind.empty() && kind != "shrub";
}

bool isPatchMesh(const Recipe& recipe) {
  return recipe.isCloseup() && (recipe.prairie_mesh || isCard(recipe.species));
}

bool isTreeMesh(const Recipe& recipe) {
  if (!recipe.asset.empty() || !recipe.isCloseup()) return false;
  // Of the shrubs, only those that grow from woody shoots have leaves of their own.
  return plantKind(recipe.species).empty() || tables::woody_shrubs(recipe.species);
}

bool isFruitShape(std::string_view shape) { return shape == "apple" || shape == "citrus"; }

bool isFloweringShape(std::string_view shape) {
  constexpr std::string_view shapes[] = {"bloom",  "flame", "magnolia", "floss",  "redbud",      "raceme",
                                         "brush", "silk",  "wattle",   "firebush", "rhododendron"};
  return std::ranges::find(shapes, shape) != std::end(shapes);
}

}  // namespace treegen
