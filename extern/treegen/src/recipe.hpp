// What a plant is grown from: the usual recipe of its species, with whatever somebody changed.
#pragma once
#include <optional>
#include <string>
#include <string_view>
#include <variant>

namespace treegen {

// The names are those of the JavaScript version, written with underscores. A number in an `optional` is
// missing unless the species or the caller says otherwise. Empty words mean the same.
struct Recipe {
  std::string species;
  std::string asset;  // "nature" or "rock", or empty for trees, shrubs, flowers, ferns, crops and grasses
  std::string detail = "balanced";  // or "closeup"
  double seed = 334;
  double resolution = 512, bark_resolution = 0;  // texels along a side of its pictures. Trees can do without: 0
  std::string height_mode;
  std::string habit, variant;

  // Shape
  double height = 10, radius = 0.36, lean = 0, bend = 0.46, spread = 0.51, lift = 0, twist = 0, droop = 0;
  double curve_res = 1, ring_res = 1;
  double trunk_noise = 0, trunk_noise_scale = 4, trunk_smooth = 1;
  double flare = 0.65, surface_roots = 0, irregularity = 0.5;
  double branches = 17, forks = 8, start = 0.27, tip_radius = 0.027, density = 1;
  std::optional<double> coastal_exposure, wind_angle;
  std::optional<double> stem_count, stem_thickness, branch_count, sub_branches, blade_count, blade_scale;  // bamboo
  std::optional<double> frond_width, frond_arch, unfurl;  // ferns
  std::string planes;                                     // how the cards of a small plant stand: cross, star...
  bool prairie_mesh = false, sterile = false, arching = false;

  // Leaves
  std::string shape;
  double leaf_size = 0.18;
  std::string leaf, tips;  // colours such as #4e752d
  double variation = 0.6, veins = 0.82, spots = 0.3;
  std::optional<double> leaf_width, leaf_bend, leaf_ribs, leaf_teeth, leaf_lobes, lobe_depth, leaf_pairs, pinnae;
  std::optional<double> leaf_fingers, needle_bundle, needle_rise, scale_rows;
  std::string leaf_form, margin, venation, arrangement, terminal_leaf, leaf_source;
  double tooth_depth = 0.05, asymmetry = 0, apex = 0, basal_notch = 0, split_tip = 0, taper = 0, vein_width = 1;
  double whorl_size = 4, leaf_spacing = 1, leaf_curl = 0, leaf_twist = 0, leaf_fold = 0, leaf_cup = 0, leaf_age = 1;
  std::optional<double> leaf_opacity, leaf_roughness;
  double autumn = 0;
  std::string autumn_colour, underside;
  double underside_mix = 0, transmission = 1;
  std::string organ, organ_colour;  // flowers, fruit or cones
  double organ_density = 0.12, organ_size = 1;

  // Bark
  std::string bark, young_bark, bark_type, bark_source;
  double bark_scale = 1, ridges = 1, weathering = 0.38, scars = 0, lichen = 0, roughness = 0.88;
  double groove_scale = 1, groove_depth = 1, grain_lean = 0, peel_lift = 0, peel_amount = 0;
  double bark_transition = 1, twig_smooth = 0;

  // Rocks
  std::string pattern, matrix, mineral;
  double width = 1, depth = 1, roundness = 0, fractures = 0, layers = 0, pores = 0, grain = 1, relief = 1;

  bool isCloseup() const { return detail == "closeup"; }
};

// The usual recipe of a species. Throws std::invalid_argument if there is none of that name.
Recipe recipeOf(std::string_view species);

// Changes one setting, by the name it has in the JavaScript version: "height", "leafSize", "habit". Numbers are
// held within the limits of the species. Throws std::invalid_argument if a name or value makes no sense.
void change(Recipe& recipe, std::string_view name, double value);
void change(Recipe& recipe, std::string_view name, std::string_view value);

// What a setting is right now. Nothing if there is none of that name, or if the species decides.
std::optional<double> numberOf(const Recipe& recipe, std::string_view name);
const std::string* textOf(const Recipe& recipe, std::string_view name);

// The group of a plant among those that cover the ground: shrub, flower, fern, crop or grass. Empty for trees.
std::string_view plantKind(std::string_view species);
bool isCard(std::string_view species);     // grass, flower, crop or fern
bool isPatchMesh(const Recipe& recipe);    // a small plant that is modelled leaf by leaf
bool isTreeMesh(const Recipe& recipe);     // a tree or shrub whose leaves are modelled
bool isFruitShape(std::string_view shape);
bool isFloweringShape(std::string_view shape);

}  // namespace treegen
