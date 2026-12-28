#include "leaves.hpp"

#include <algorithm>
#include <cmath>

#include "table.hpp"

namespace treegen {

namespace {

// --- Conifers -----------------------------------------------------------------

struct Number {
  std::string_view name;
  double value;
};

// How far the needles of pines reach, in millimetres. These are values to draw with, not measurements. Only true
// pines are listed: a name such as "Wollemi Pine" is not enough.
constexpr Number pines[] = {
    {"Scots Pine", 52},
    {"Italian Stone Pine", 125},
    {"Eastern White Pine", 90},
    {"Japanese Black Pine", 103},
    {"Jack Pine", 34},
    {"Great Basin Bristlecone Pine", 24},
    {"Swiss Stone Pine", 72},
    {"Mexican Blue Pine", 83},
    {"Mexican Weeping Pine", 190},
    {"Maritime Pine", 165},
    {"Aleppo Pine", 87},
    {"Gray Pine", 240},
    {"Longleaf Pine", 310},
    {"Ponderosa Pine", 180},
    {"Himalayan Blue Pine", 140},
    {"Lacebark Pine", 76},
    {"Radiata Pine", 121},
    {"Lodgepole Pine", 53},
    {"Sugar Pine", 82},
    {"Jeffrey Pine", 178},
    {"Coulter Pine", 210},
    {"Torrey Pine", 242},
    {"Knobcone Pine", 116},
    {"Bishop Pine", 110},
    {"Western White Pine", 82},
    {"Whitebark Pine", 58},
    {"Limber Pine", 57},
    {"Rocky Mountain Bristlecone Pine", 28},
    {"Two-needle Pinyon", 39},
    {"Loblolly Pine", 174},
    {"Slash Pine", 228},
    {"Shortleaf Pine", 94},
    {"Pitch Pine", 98},
    {"Red Pine", 135},
    {"Virginia Pine", 53},
    {"Austrian Pine", 130},
    {"Mountain Pine", 54},
    {"Canary Island Pine", 253},
    {"Turkish Pine", 125},
    {"Japanese Red Pine", 93},
    {"Japanese White Pine", 48},
    {"Chinese Pine", 126},
    {"Korean Pine", 94},
    {"Chir Pine", 255},
    {"Dwarf Stone Pine", 55},
};

// Needles from and to in millimetres, the length of a shoot in metres, the lift of its side shoots and how needles
// spread around the axis.
constexpr struct {
  std::string_view name;
  double min, max, length, sweep, depth;
} spruces[] = {
    {"Norway Spruce", 10, 25, 0.59, 0.54, 1},
    {"Blue Spruce", 16, 30, 0.54, 0.39, 1},
    {"Black Spruce", 6, 15, 0.38, 0.62, 0.96},
    {"Sitka Spruce", 15, 25, 0.74, 0.52, 0.81},
    {"West Himalayan Spruce", 33, 55, 0.84, 0.73, 1},
    {"White Spruce", 15, 20, 0.59, 0.58, 1},
    {"Red Spruce", 8, 25, 0.56, 0.56, 0.96},
    {"Engelmann Spruce", 16, 30, 0.71, 0.48, 1},
    {"Serbian Spruce", 8, 20, 0.52, 0.63, 0.49},
    {"Oriental Spruce", 6, 8, 0.53, 0.56, 0.74},
};

// Layout, length of a shoot in metres, length and half the width of a blade in millimetres, aspect, side shoots.
constexpr struct {
  std::string_view name, layout;
  double length, size, width, aspect;
  int forks;
  CordPlan cords{};
} branchlets[] = {
    {"Norfolk Island Pine", "awl", 0.76, 12, 2.1, 0.95, 15},
    {"Paraná Pine", "lance", 0.58, 49, 3.55, 1.83, 6, {.burst = true}},
    {"Bunya Pine", "lance", 1.35, 52, 9, 1, 0, {.burst = true, .weep = 0.4}},
    {"Wollemi Pine", "ranks", 0.62, 49, 3.8, 0.74, 0},
    {"Japanese Umbrella Pine", "whorl", 0.61, 110, 1.72, 0.87, 6},
    {"Atlas Cedar", "spur", 0.65, 26, 0.94, 0.91, 10},
    {"Deodar Cedar", "spur", 0.75, 41, 0.94, 0.9, 8},
    {"Cedar of Lebanon", "spur", 0.73, 32, 0.95, 0.89, 10},
    {"Douglas Fir", "fir", 0.71, 28, 0.98, 1.05, 12},
    {"Western Hemlock", "fir", 0.62, 18, 0.87, 1.17, 15},
    {"European Silver Fir", "fir", 0.515, 27, 1.04, 1.03, 8},
    {"Eastern Hemlock", "fir", 0.51, 15, 0.83, 1.16, 14},
    {"Subalpine Fir", "fir", 0.504, 32, 0.96, 0.92, 9},
    {"Balsam Fir", "fir", 0.545, 24, 1.03, 0.95, 8},
    {"Grand Fir", "fir", 0.57, 44, 1.22, 0.98, 7},
    {"Noble Fir", "fir", 0.53, 31, 1.04, 1.02, 8},
    {"White Fir", "fir", 0.615, 48, 1.28, 0.93, 7},
    {"Nordmann Fir", "fir", 0.545, 29, 1.13, 0.94, 9},
    {"Korean Fir", "fir", 0.428, 19, 1.02, 1.09, 8},
    {"European Larch", "larch", 0.59, 31, 0.68, 0.92, 7},
    {"Tamarack", "larch", 0.47, 24, 0.63, 0.87, 6},
    {"Japanese Larch", "larch", 0.64, 34, 0.75, 0.98, 8},
    {"Coast Redwood", "coastal", 0.58, 23, 1.42, 1.02, 10},
    {"Dawn Redwood", "opposite", 0.62, 21, 1.15, 1.09, 16},
    {"Bald Cypress", "alternate", 0.51, 17, 0.94, 0.98, 13},
    {"Giant Sequoia", "sequoia", 0.84, 12, 1.96, 1.38, 16},
    {"Western Larch", "larch", 0.63, 35, 0.72, 0.96, 7},
    {"Siberian Larch", "larch", 0.58, 31, 0.62, 0.93, 8},
    {"Northern White Cedar", "fan", 0.34, 4.7, 1.2, 1.07, 11},
    {"Western Redcedar", "fan", 0.63, 6, 1.25, 1.14, 14},
    {"Japanese Cedar", "awl", 0.64, 14, 1.55, 1.13, 16},
    {"Rocky Mountain Juniper", "cypress", 0.31, 3.1, 0.91, 1.14, 10},
    {"Hinoki Cypress", "fan", 0.48, 3.2, 1.02, 1.04, 15},
    {"Chilean Cedar", "cypress", 0.33, 5.1, 1.36, 1.11, 11},
    {"Italian Cypress", "cypress", 0.342, 4.7, 1.06, 0.97, 10},
    {"Monterey Cypress", "cypress", 0.486, 5.5, 1.22, 1.22, 12},
    {"Patagonian Cypress", "trimerous", 0.537, 2.95, 0.91, 1.26, 14},
    {"Japanese Hemlock", "fir", 0.574, 18, 0.894, 1.05, 11},
    {"Japanese Fir", "fir", 0.563, 32, 1.233, 0.977, 9},
    {"Sacred Fir", "fir", 0.538, 28, 0.991, 0.954, 8},
    {"Pacific Silver Fir", "fir", 0.468, 24, 1.056, 0.92, 9},
    {"Eastern Redcedar", "cypress", 0.361, 4.4, 1.2, 0.84, 9},
    {"Atlantic White Cedar", "fan", 0.49, 4.3, 1.14, 1.06, 12},
    {"Alaska Yellow Cedar", "fan", 0.41, 5.9, 1.18, 1.24, 13},
    {"Siberian Fir", "fir", 0.53, 26, 0.855, 0.9, 9},
    {"African Pencil Cedar", "cypress", 0.52, 2.9, 0.83, 1.13, 15},
    {"Rimu", "awl", 0.69, 4.9, 0.76, 1.14, 17},
    {"Kahikatea", "awl", 0.63, 5.8, 0.79, 1.07, 17},
    {"Tōtara", "yew", 0.38, 26, 1.73, 1.13, 9, {.burst = true}},
    {"Mataī", "yew", 0.57, 14, 0.99, 1.08, 16},
    {"Chilean Plum Yew", "yew", 0.53, 19, 1.24, 1.07, 13},
    {"English Yew", "yew", 0.386, 26, 1.36, 1.13, 7},
    {"Cape Cypress", "cypress", 0.36, 3.4, 0.9, 1, 10},
    {"Willowmore Cedar", "cypress", 0.62, 4.4, 1.15, 1.1, 14},
    {"Flaky Juniper", "awl", 0.17, 6.4, 0.72, 0.82, 7},
    {"Creeping Juniper", "awl", 0.15, 4.2, 0.72, 0.78, 8},
    {"Miro", "yew", 0.46, 21, 1.35, 1.12, 11},
    {"Hall’s Tōtara", "yew", 0.36, 29, 2.05, 1.16, 8, {.burst = true}},
    {"Silver Pine", "cypress", 0.62, 4.2, 1.7, 1.1, 5, {.burst = true, .weep = 0.62, .plan = "cord"}},
    {"Pink Pine", "cypress", 0.24, 3.4, 1.8, 1.1, 7, {.burst = true}},
    {"Kawaka", "fan", 0.44, 5.6, 1.3, 1, 11, {.plan = "fern", .angle = 0.93, .fingers = 9, .tilt = 0.5, .gap = 3.1}},
    {"Pāhautea", "fan", 0.32, 3.4, 1.15, 1, 9, {.plan = "fern", .angle = 0.72, .fingers = 7, .tilt = 1.12, .gap = 2.4,
     .square = true}},
};

// --- Leaves -------------------------------------------------------------------

// The species that stands for a shape which somebody chose for another tree.
constexpr struct {
  std::string_view shape, species;
} families[] = {
    {"oak", "English Oak"},
    {"maple", "Japanese Maple"},
    {"oval", "American Elm"},
    {"pine", "Scots Pine"},
    {"needle", "Norway Spruce"},
    {"lance", "Tasmanian Blue Gum"},
    {"compound", "Black Walnut"},
    {"scale", "Hinoki Cypress"},
    {"palmate", "Horse Chestnut"},
    {"pleated", "Bismarck Palm"},
    {"fern", "Silver Tree Fern"},
    {"round", "Quaking Aspen"},
    {"star", "Sweetgum"},
    {"fan", "Ginkgo"},
    {"frond", "Coconut Palm"},
    {"bloom", "Cherry Bloom"},
    {"sword", "Dragon's Blood Tree"},
    {"flame", "Royal Poinciana"},
    {"redbud", "Eastern Redbud"},
    {"magnolia", "Southern Magnolia"},
    {"floss", "Silk Floss Tree"},
    {"raceme", "Golden Chain Tree"},
    {"brush", "Pōhutukawa"},
    {"silk", "Persian Silk Tree"},
    {"tulip", "American Tulip Tree"},
    {"wattle", "Golden Wattle"},
    {"firebush", "Chilean Firebush"},
    {"succulent", "Quiver Tree"},
    {"paddle", "Traveller’s Tree"},
    {"seagrape", "Sea Grape"},
    {"rhododendron", "Himalayan Rhododendron"},
    {"apple", "Apple Tree"},
    {"citrus", "Sweet Orange"},
};

// The share of a card that the stalk takes up.
constexpr Number petioles[] = {
    {"Silver Birch", 0.136},
    {"River Birch", 0.121},
    {"Paper Birch", 0.104},
    {"Mountain Birch", 0.094},
    {"Himalayan Birch", 0.117},
    {"Quaking Aspen", 0.234},
    {"Ginkgo", 0.116},
};

template <typename T, size_t n>
const T* find(const T (&list)[n], std::string_view name) {
  const auto* found = std::ranges::find_if(list, [&](const T& entry) {
    if constexpr (requires { entry.shape; }) return entry.shape == name;
    else return entry.name == name;
  });
  return found == std::end(list) ? nullptr : found;
}

constexpr struct {
  std::string_view name;
  std::optional<double> LeafProfile::* field;
} numbers[] = {
    {"width", &LeafProfile::width},
    {"pairs", &LeafProfile::pairs},
    {"pinnae", &LeafProfile::pinnae},
    {"curve", &LeafProfile::curve},
    {"ribs", &LeafProfile::ribs},
    {"teeth", &LeafProfile::teeth},
    {"bend", &LeafProfile::bend},
    {"slender", &LeafProfile::slender},
    {"terminalWidth", &LeafProfile::terminalWidth},
    {"rise", &LeafProfile::rise},
    {"tuft", &LeafProfile::tuft},
    {"leafletWidth", &LeafProfile::leafletWidth},
    {"fingers", &LeafProfile::fingers},
    {"fingerWidth", &LeafProfile::fingerWidth},
    {"petiolule", &LeafProfile::petiolule},
    {"tooth", &LeafProfile::tooth},
    {"rows", &LeafProfile::rows},
    {"firstPair", &LeafProfile::firstPair},
    {"lastPair", &LeafProfile::lastPair},
    {"depth", &LeafProfile::depth},
    {"lobes", &LeafProfile::lobes},
    {"bloom", &LeafProfile::bloom},
    {"bloomScale", &LeafProfile::bloomScale},
    {"stagger", &LeafProfile::stagger},
    {"petiole", &LeafProfile::petiole},
    {"split", &LeafProfile::split},
    {"acuminate", &LeafProfile::acuminate},
    {"bracts", &LeafProfile::bracts},
    {"secondary", &LeafProfile::secondary},
    {"sweep", &LeafProfile::sweep},
    {"spread", &LeafProfile::spread},
    {"terminalTeeth", &LeafProfile::terminalTeeth},
    {"lengthScale", &LeafProfile::lengthScale},
    {"joints", &LeafProfile::joints},
    {"cleft", &LeafProfile::cleft},
    {"twigs", &LeafProfile::twigs},
    {"sunTile", &LeafProfile::sunTile},
};
constexpr struct {
  std::string_view name;
  bool LeafProfile::* field;
} flags[] = {
    {"divided", &LeafProfile::divided},
    {"bifoliate", &LeafProfile::bifoliate},
    {"arcuate", &LeafProfile::arcuate},
    {"compound", &LeafProfile::compound},
    {"serrated", &LeafProfile::serrated},
    {"scales", &LeafProfile::scales},
    {"finePinnules", &LeafProfile::finePinnules},
    {"jointed", &LeafProfile::jointed},
    {"alternatePinnules", &LeafProfile::alternatePinnules},
    {"pointedHeart", &LeafProfile::pointedHeart},
    {"basalRibs", &LeafProfile::basalRibs},
    {"threeLobed", &LeafProfile::threeLobed},
    {"circular", &LeafProfile::circular},
    {"obovate", &LeafProfile::obovate},
    {"tipSpray", &LeafProfile::tipSpray},
    {"blunt", &LeafProfile::blunt},
    {"juvenile", &LeafProfile::juvenile},
    {"pointed", &LeafProfile::pointed},
    {"lobed", &LeafProfile::lobed},
    {"deepSinus", &LeafProfile::deepSinus},
    {"equalPairs", &LeafProfile::equalPairs},
    {"lobedPinnae", &LeafProfile::lobedPinnae},
    {"rounded", &LeafProfile::rounded},
    {"largeUpperPair", &LeafProfile::largeUpperPair},
    {"waist", &LeafProfile::waist},
    {"butterfly", &LeafProfile::butterfly},
    {"angled", &LeafProfile::angled},
    {"needled", &LeafProfile::needled},
    {"brush", &LeafProfile::brush},
};
constexpr struct {
  std::string_view name;
  std::string_view LeafProfile::* field;
} words[] = {
    {"form", &LeafProfile::form},
    {"oak", &LeafProfile::oak},
    {"palm", &LeafProfile::palm},
    {"axillary", &LeafProfile::axillary},
    {"blade", &LeafProfile::blade},
    {"marks", &LeafProfile::marks},
    {"dry", &LeafProfile::dry},
};

// Lays the cells of a row over a profile. Only those that start with `prefix`.
void apply(LeafProfile& profile, const Row& row, std::string_view prefix = {}) {
  for (const auto& cell : row.cells()) {
    if (!cell.name.starts_with(prefix)) continue;
    const std::string_view name = cell.name.substr(prefix.size());
    if (const auto* number = find(numbers, name)) profile.*number->field = cell.number;
    else if (const auto* flag = find(flags, name)) profile.*flag->field = cell.number != 0;
    else if (const auto* word = find(words, name)) profile.*word->field = cell.word;
    else if (name == "terminal") profile.terminal = cell.number != 0;
    else if (name == "gumWax") profile.gumWax = cell.number;
    else if (name == "marble") profile.marble = cell.number;
    else if (name == "thin") profile.thin = cell.number;
    else if (name == "upright") profile.upright = cell.number;
    else if (name == "dense") profile.dense = cell.number;
    else if (name == "turned") profile.turned = int(cell.number);
    else if (name == "wave") profile.wave = cell.number;
    else if (name == "refine") profile.refine = cell.number;
    else if (name == "keepGrid") profile.keepGrid = cell.number != 0;
  }
  if (row.has("flush.length")) profile.flush = {row.number("flush.0"), row.number("flush.1"), row.number("flush.2")};
}

std::optional<Pinnule> pinnule(const Row& row) {
  if (!row.has("pinnule.half")) return {};
  return Pinnule{row.number("pinnule.half"), row.number("pinnule.depth"), row.number("pinnule.lobes"),
                 row.number("pinnule.tip"), row.number("pinnule.round")};
}

std::optional<Spray> flatSpray(const Row& row) {
  if (!row.has("sprig.style")) return {};
  Spray spray;
  spray.style = row.text("sprig.style");
  spray.twig = row.text("sprig.twig");
  spray.span = row.number("sprig.span");
  spray.forks = int(row.number("sprig.forks", spray.forks));
  spray.angle = row.number("sprig.angle", spray.angle);
  spray.gap = row.number("sprig.gap", spray.gap);
  spray.turn = row.number("sprig.turn", spray.turn);
  spray.rise = row.number("sprig.rise", spray.rise);
  spray.thick = row.number("sprig.thick", spray.thick);
  spray.opposite = row.number("sprig.opposite") != 0;
  return spray;
}

std::optional<Sprig> cardSprig(const Row& row) {
  if (!row.has("leafSpray.form")) return {};
  Sprig sprig;
  sprig.form = row.text("leafSpray.form");
  sprig.twig = row.text("leafSpray.twig");
  constexpr struct {
    std::string_view name;
    double Sprig::* field;
  } fields[] = {
      {"leafSpray.width", &Sprig::width},   {"leafSpray.first", &Sprig::first},
      {"leafSpray.last", &Sprig::last},     {"leafSpray.length", &Sprig::length},
      {"leafSpray.half", &Sprig::half},     {"leafSpray.angle", &Sprig::angle},
      {"leafSpray.hub", &Sprig::hub},       {"leafSpray.belly", &Sprig::belly},
      {"leafSpray.round", &Sprig::round},   {"leafSpray.stalk", &Sprig::stalk},
      {"leafSpray.ribs", &Sprig::ribs},     {"leafSpray.teeth", &Sprig::teeth},
      {"leafSpray.tooth", &Sprig::tooth},   {"leafSpray.veins", &Sprig::veins},
      {"leafSpray.midrib", &Sprig::midrib}, {"leafSpray.twigEnd", &Sprig::twig_end},
      {"leafSpray.twigWidth", &Sprig::twig_width}, {"leafSpray.wave", &Sprig::wave},
      {"leafSpray.waves", &Sprig::waves},   {"leafSpray.whorl", &Sprig::whorl},
      {"leafSpray.fold", &Sprig::fold},     {"leafSpray.arch", &Sprig::arch},
      {"leafSpray.curl", &Sprig::curl},
  };
  for (const auto& [name, field] : fields) sprig.*field = row.number(name, sprig.*field);
  sprig.pairs = int(row.number("leafSpray.pairs"));
  sprig.count = int(row.number("leafSpray.count"));
  sprig.rows = int(row.number("leafSpray.rows", sprig.rows));
  sprig.coarse = int(row.number("leafSpray.coarse", sprig.coarse));
  return sprig;
}

std::optional<PineShoot> pineShoot(std::string_view name, const Recipe& usual, double width) {
  const Number* reach = find(pines, name);
  if (!reach) return {};
  PineShoot shoot;
  const double needle = reach->value / 1000;
  shoot.is_foxtail = needle <= 0.03;
  shoot.burst = !shoot.is_foxtail;
  // As large as the crown of the usual recipe asks for, so that changing only the height leaves needles alone. The
  // stem is longer than the longest needles at its end, also on dwarf forms.
  const double usual_length = std::min(1.13, usual.height * usual.leaf_size * 0.151);
  shoot.length = shoot.is_foxtail ? 0.3 : std::max({0.24, needle * 1.95, usual_length});
  // The species decides how limp the needles are. `droop` of the tree changes the direction of its branches, and
  // must not change the picture. Longleaf pine holds even its long needles out in a round pompom.
  shoot.weep = needle > 0.3 ? 0 : std::min(1.0, std::max(needle > 0.25 ? 0.4 : 0, (usual.droop - 0.27) * 2.4));
  // One card stands for several real shoots of a tall tree. Its needles are longer in proportion, so that the tufts
  // still show across the whole crown.
  shoot.needle = shoot.is_foxtail ? needle : std::max(needle, std::min(needle * 2.5, shoot.length * 0.34));
  shoot.scale = shoot.length / usual.leaf_size;
  // A round tuft needs a wide card. Hanging needles fold into tassels.
  shoot.aspect = shoot.is_foxtail ? 1.15 : 0.5 / width * (1 - 0.4 * shoot.weep);
  return shoot;
}

std::optional<SpruceShoot> spruceShoot(std::string_view name, const Recipe& usual) {
  const auto* kind = find(spruces, name);
  if (!kind) return {};
  SpruceShoot shoot;
  shoot.length = kind->length;
  shoot.scale = kind->length / usual.leaf_size;
  shoot.aspect = kind->max > 30 ? 0.96 : 0.81;
  shoot.min = kind->min;
  shoot.max = kind->max;
  shoot.sweep = kind->sweep;
  shoot.depth = kind->depth;
  return shoot;
}

std::optional<Branchlet> branchlet(std::string_view name, const Recipe& usual) {
  const auto* kind = find(branchlets, name);
  if (!kind) return {};
  Branchlet shoot;
  shoot.length = kind->length;
  shoot.scale = kind->length / usual.leaf_size;
  shoot.aspect = kind->aspect;
  shoot.layout = kind->layout;
  shoot.size = kind->size / 1000;
  shoot.width = kind->width / 1000;
  shoot.forks = kind->forks;
  shoot.cords = kind->cords;
  shoot.burst = kind->cords.burst;
  shoot.weep = kind->cords.weep;
  return shoot;
}

bool isOne(std::string_view word, std::initializer_list<std::string_view> list) {
  return std::ranges::find(list, word) != list.end();
}

}  // namespace

LeafProfile leafProfile(const Recipe& p) {
  const bool is_grafted = !p.leaf_source.empty() && p.leaf_source != "native";
  const Recipe own = recipeOf(p.species);
  std::string_view donor;
  if (is_grafted) donor = p.leaf_source;
  else if (own.shape == p.shape) donor = p.species;
  else if (const auto* family = find(families, p.shape)) donor = family->species;
  const bool is_native = donor == p.species || p.leaf_source == donor;
  const bool has_native_form = p.leaf_form.empty() || p.leaf_form == "native";
  const Recipe usual = is_grafted ? recipeOf(donor) : own;

  LeafProfile profile;
  const Row& leaves = tables::leaf_profiles(donor);
  apply(profile, leaves);
  if (has_native_form) apply(profile, tables::shrub_leaves(donor));
  profile.pinnule = pinnule(leaves);
  profile.sprig = cardSprig(leaves);
  if (donor != p.species && p.shape == "bloom" && own.shape == "bloom") {
    const Row& host = tables::leaf_profiles(p.species);
    profile.axillary = host.text("axillary");
    profile.bloom = host.maybe("bloom");
    profile.bloomScale = host.maybe("bloomScale");
  }
  // Leafy twigs belong to the crown of their species, so a grafted blade leaves them out.
  if (donor != p.species) profile.twigs.reset();
  if (profile.twigs) profile.spray = flatSpray(leaves);
  const Row& scaffold = tables::scaffolds(donor);
  const bool is_gum = is_native && (p.shape == "lance" || donor == "Dwarf Apple") && scaffold.has("adultLength");
  if (is_gum) profile.adultLength = scaffold.number("adultLength");
  if (is_native && tables::broadleaves(donor) && has_native_form) {
    apply(profile, tables::broadleaves(donor), "blade.");
    profile.blade = donor;
    if (p.margin == "entire") profile.tooth = 0;
  }
  if (is_native && tables::evergreens(donor) && has_native_form) {
    profile.blade = donor;
    if (p.shape == "frond" || p.shape == "lance") profile.petiole = 0.027;
  }
  if (is_native && donor == "Iriartea deltoidea" && has_native_form) profile.wedge = true;
  if (const Number* petiole = find(petioles, donor); petiole && is_native && has_native_form) {
    profile.blade = donor;
    profile.petiole = petiole->value;
  }
  if (is_gum && has_native_form) {
    profile.blade = donor;
    if (!profile.petiole) profile.petiole = 0.105;
    profile.bend = std::max(0.15, profile.bend.value_or(0));
    if (donor != "River Red Gum") {
      profile.gumBlade = true;
      profile.gumWax = isOne(donor, {"Ghost Gum", "Mugga Ironbark", "Tasmanian Blue Gum"}) ? 0.23 : 0.045;
    }
    if (donor == "Dwarf Apple") {
      // This shrub keeps its broad pairs, which clasp the stem, for life.
      profile.gumJuvenile = 0.95;
      profile.petiole = profile.bend = 0.03;
      profile.width = 0.3;
    }
    if (isOne(donor, {"Red Mallee", "Snow Gum", "Tasmanian Blue Gum"})) {
      const double maturity = p.leaf_age * (p.habit == "sapling" ? 0.19 : 1);
      const double youth = std::max(0.0, 1 - maturity * 1.58);
      profile.gumJuvenile = youth;
      if (youth) {
        profile.width = profile.width.value_or(0.15) * (1 - youth) + 0.385 * youth;
        *profile.petiole *= 1 - 0.66 * youth;
        *profile.bend *= 1 - 0.82 * youth;
        profile.gumWax += 0.43 * youth;
      }
    }
  }
  if (is_native && isOne(p.shape, {"needle", "pine", "scale"})) profile.branchlet = branchlet(donor, usual);
  if (!profile.branchlet && leaves.has("branchlet.length")) {
    profile.branchlet = Branchlet{{leaves.number("branchlet.length"), leaves.number("branchlet.scale"),
                                   leaves.number("branchlet.aspect")},
                                  leaves.text("branchlet.layout"), leaves.number("branchlet.size"),
                                  leaves.number("branchlet.width"), int(leaves.number("branchlet.forks"))};
  }
  if (p.shape == "needle" && is_native) profile.spruce = spruceShoot(donor, usual);
  if (p.shape == "needle" || p.shape == "pine") {
    const double width = profile.width.value_or(0.4);
    if (is_native) profile.pine = pineShoot(donor, usual, width);
    else if (p.shape == "pine") profile.pine = pineShoot(donor, recipeOf(donor), width);
    if (!profile.pine && leaves.has("pine.length")) {
      profile.pine = PineShoot{{leaves.number("pine.length"), leaves.number("pine.scale"), leaves.number("pine.aspect"),
                                leaves.number("pine.burst") != 0, leaves.number("pine.weep")},
                               leaves.number("pine.needle")};
    }
    if (!profile.pairs) profile.pairs = p.shape == "pine" ? 7 : 14;
    if (!profile.rise) profile.rise = 0.37;
  }
  if (p.shape == "compound") {
    if (!profile.pairs) profile.pairs = 6;
    if (!profile.terminal) profile.terminal = true;
  }

  // What somebody set by hand.
  const auto set = [](std::optional<double>& into, const std::optional<double>& value) {
    if (value) into = value;
  };
  set(profile.width, p.leaf_width);
  set(profile.bend, p.leaf_bend);
  set(profile.ribs, p.leaf_ribs);
  set(profile.teeth, p.leaf_teeth);
  set(profile.lobes, p.leaf_lobes);
  set(profile.depth, p.lobe_depth);
  set(profile.pairs, p.leaf_pairs);
  set(profile.pinnae, p.pinnae);
  set(profile.fingers, p.leaf_fingers);
  set(profile.tuft, p.needle_bundle);
  set(profile.rise, p.needle_rise);
  set(profile.rows, p.scale_rows);
  if (!has_native_form) profile.form = p.leaf_form;
  if (!p.terminal_leaf.empty() && p.terminal_leaf != "native") profile.terminal = p.terminal_leaf == "present";
  if (p.margin == "entire") profile.teeth = profile.tooth = 0;

  const double maturity = p.leaf_age * (profile.juvenile && p.habit == "sapling" ? 0.15 : 1);
  if (maturity < 1 && !profile.gumJuvenile) {
    profile.youth = 1 - maturity;
    if (profile.width.value_or(0)) *profile.width *= 1 - *profile.youth * (profile.juvenile ? 0.68 : 0.24);
    if (profile.juvenile) {
      profile.form = "strap";
      profile.teeth = 14;
    }
  }
  return profile;
}

const Row* treeFlower(const Recipe& p) {
  const Row& row = tables::tree_flowers(p.species);
  if (!row || !p.asset.empty()) return nullptr;
  const bool has_own = row.has("own.length");
  if (p.organ != (has_own ? "flower" : "native")) return nullptr;
  if (!has_own && (!row.has("colour") || row.has("tips")) && !isFloweringShape(p.shape)) return nullptr;
  return &row;
}

const Row* treeFruit(const Recipe& p) {
  const Row& row = tables::tree_fruit(p.species);
  if (!row || !p.asset.empty() || p.organ != "native" || p.density <= 0.05) return nullptr;
  if (isOne(p.habit, {"sapling", "winter", "dead", "charred", "pollarded", "uprooted"})) return nullptr;
  return &row;
}

std::string_view organShape(const Recipe& p) {
  if (p.organ == "none") return {};
  if (p.organ == "flower") return p.species == "Silver Wattle" ? "wattle" : "bloom";
  if (p.organ == "fruit") return "apple";
  if (p.organ == "cone") return "cone";
  return p.shape;
}

bool isGumBlossom(const Recipe& p) { return p.organ == "flower" && tables::scaffolds(p.species).has("adultLength"); }

double autumnMix(const Recipe& p) {
  // Kerda uses all of its foliage for flowers on bare green stems.
  const bool can_turn = p.asset.empty() && p.planes.empty() && p.species != "Kerda" &&
                        !isOne(p.shape, {"pine", "needle", "scale", "frond", "pleated", "sword", "paddle", "succulent", "fern"});
  return p.autumn && can_turn ? smoothstep(p.autumn, 0, 0.32) : 0;
}

Colour atlasColour(const Colour& green, double mix) {
  return green.toSrgb().lerp({parchment[0], parchment[1], parchment[2]}, mix).toLinear();
}

}  // namespace treegen
