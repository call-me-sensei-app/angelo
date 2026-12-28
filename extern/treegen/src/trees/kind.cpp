#include "kind.hpp"

#include <algorithm>

namespace treegen {

bool Kind::is(std::initializer_list<std::string_view> names) const { return std::ranges::find(names, name_) != names.end(); }

double branchReach(const std::vector<double>& widths, double u) {
  const double t = u * double(widths.size() - 1);
  const size_t i = std::min(size_t(t), widths.size() - 2);
  return widths[i] + (t - double(i)) * (widths[i + 1] - widths[i]);
}

double crownDome(const CrownForm& form, const Recipe& p) {
  if (form.flat) return form.flat;
  if (form.dome) return *form.dome;
  if (form.is_spire || form.rosette || form.tuft || !form.bole.empty() || form.tiers || form.lower_drop) return 0;
  if (form.fork_start || form.arch > 0.195 || p.shape == "needle" || p.shape == "pine" || p.shape == "scale") return 0;
  return 0.7;
}

double leaderRadius(const LeaderForm& form, double start, double t) {
  const double split = std::min(0.9, start / form.height), crown = std::max(0.0, (t - split) / (1 - split));
  return (0.99 - 0.26 * t) * (1 - 0.965 * std::pow(crown, 0.87));
}

bool hasSurfaceRoots(std::string_view species, std::string_view habit) {
  // Roots of a kind of their own, and stems without wood.
  constexpr std::string_view specialised[] = {"Traveller’s Tree", "Cabbage Tree", "Mountain Cabbage Tree", "Joshua Tree",
                                              "Dragon's Blood Tree", "Quiver Tree", "Rhizophora racemosa", "Bald Cypress"};
  const std::string_view shape = tables::country_trees(species).text("shape");
  return habit != "uprooted" && plantKind(species).empty() && !tables::shrubs(species) && std::ranges::find(specialised, species) == std::end(specialised) &&
         shape != "frond" && shape != "pleated" && !species.ends_with(" Palm") && !species.ends_with(" Tree Fern") &&
         !species.ends_with(" Mangrove");
}

Kind::Kind(const Recipe& p) : name_(p.species) {
  if (const Row& row = tables::crowns(name_)) {
    crown = {.stem = row.number("stem"),
             .widths = row.numbers("widths"),
             .bole = row.numbers("bole"),
             .arch = row.number("arch"),
             .fork_lift = row.number("forkLift"),
             .lower_drop = row.number("lowerDrop"),
             .tiers = int(row.number("tiers")),
             .buttress = row.number("buttress"),
             .dome = row.maybe("dome"),
             .flat = row.number("flat"),
             .fork_start = row.maybe("forkStart"),
             .curtain = row.number("curtain"),
             .plates = row.number("plates"),
             .sag = row.number("sag"),
             .stems = int(row.number("stems")),
             .ropes = int(row.number("ropes")),
             .rosette = int(row.number("rosette")),
             .tuft = int(row.number("tuft")),
             .parasol = int(row.number("parasol")),
             .blade_rows = {int(row.number("bladeRows.0")), int(row.number("bladeRows.1"))},
             .draw = row.text("draw"),
             .is_spire = row.number("spire") != 0,
             .is_domed = row.number("domed") != 0,
             .is_pointed = row.number("pointed") != 0};
  }
  if (const Row& row = tables::scaffolds(name_); row && p.habit != "pollarded") {
    leaders = {int(row.number("arms")), row.number("height"), row.number("reach"), row.number("drop"), row.number("bend"),
               row.number("basal") != 0, row.number("fill") != 0, row.has("adultLength")};
  }
  if (const Row& row = tables::broadleaves(name_))
    broadleaf = {row.number("crown.lower"), row.number("crown.upper"), row.number("crown.fork"), row.number("crown.tip")};
  if (const Row& row = tables::shrubs(name_)) bush = &row;
  if (const Row& row = tables::fronds(name_)) feather = &row;
  if (is({"Monterey Cypress"})) {
    const double angle = p.wind_angle.value_or(0) * PI / 180;
    coast = V3{std::cos(angle), 0, std::sin(angle)};
  }
  const std::string_view country = tables::country_trees(name_).text("shape");

  date = is({"Canary Island Date Palm"});
  desert_date = is({"Date Palm"});
  wax_palm = is({"Quindío Wax Palm"});
  royal = is({"Cuban Royal Palm"});
  acai = is({"Açaí Palm"});
  doum = is({"Doum Palm"});
  windmill = is({"Windmill Palm"});
  washingtonia = is({"California Fan Palm"});
  wine = is({"Chilean Wine Palm"});
  traveller = is({"Traveller’s Tree"});
  silver_fern = is({"Silver Tree Fern"});
  coconut = is({"Coconut Palm"});
  fern = silver_fern || is({"Tasmanian Tree Fern"});
  fan_palm = doum || windmill || washingtonia || country == "pleated" || is({"Bismarck Palm"});
  palm = wax_palm || country == "frond" || (feather && feather->has("frond")) || wine || traveller || royal || acai || desert_date || fern || date || fan_palm || coconut;

  cabbage = is({"Cabbage Tree"});
  joshua = cabbage || is({"Joshua Tree"});
  quiver = is({"Quiver Tree"});
  dragon = is({"Dragon's Blood Tree"}) || (crown && crown->rosette);

  spruce = (crown && crown->is_spire) ||
           is({"Mexican Weeping Pine", "Siberian Fir", "Blue Spruce", "Norway Spruce", "Black Spruce", "Douglas Fir"});
  pine = p.shape == "pine";
  larch = is({"Tamarack", "European Larch", "Japanese Larch"});
  dawn = is({"Dawn Redwood"});
  giant = is({"Giant Sequoia"});
  redwood = is({"Coast Redwood"});
  bald = is({"Bald Cypress"});
  bristle = is({"Great Basin Bristlecone Pine"});
  swiss = is({"Swiss Stone Pine"});
  patula = is({"Mexican Weeping Pine"});
  jack = is({"Jack Pine"});
  white_pine = is({"Eastern White Pine"});
  black_pine = is({"Japanese Black Pine"});
  deodar = is({"Deodar Cedar"});
  cedar = is({"Atlas Cedar"});
  stone = is({"Italian Stone Pine"});
  norfolk = is({"Norfolk Island Pine"});
  parana = is({"Paraná Pine"});
  puzzle = is({"Monkey Puzzle"});
  kauri = is({"Kauri"});
  yellowwood = is({"Outeniqua Yellowwood"});
  yew = is({"English Yew"});
  cypress = is({"Italian Cypress"});

  oak = is({"English Oak", "Northern Red Oak"});
  beech = is({"European Hornbeam", "European Beech"});
  silver_birch = is({"Silver Birch"});
  paper_birch = is({"Paper Birch"});
  river_birch = is({"River Birch"});
  himalayan = is({"Himalayan Birch"});
  birch = himalayan || paper_birch || river_birch;
  mountain_birch = is({"Mountain Birch"});
  alder = is({"Black Alder"});
  aspen = is({"Quaking Aspen"});
  ghaf = is({"Ghaf Tree"});
  willow = ghaf || (crown && crown->curtain) || is({"Weeping Willow"});
  ginkgo = is({"Ginkgo"});
  tulip = is({"American Tulip Tree"});
  snow = is({"Snow Gum"});
  gum = snow || is({"American Sycamore", "River Red Gum"});
  rainbow = is({"Rainbow Eucalyptus"});
  olive = is({"Mediterranean Olive"});
  cork = is({"Cork Oak"});
  fig = is({"Moreton Bay Fig"});
  marula = is({"Marula"});
  floss = is({"Silk Floss Tree"});
  baobab = is({"African Baobab"});
  grandidier = is({"Grandidier’s Baobab"});
  banyan = is({"Indian Banyan"});
  poinciana = is({"Royal Poinciana", "Golden Trumpet Tree"});
  umbrella = is({"Flat-top Acacia"});
  kapok = is({"Kapok"});
  tualang = is({"Tualang"});
  brazil = is({"Brazil Nut Tree"});
  guanacaste = is({"Guanacaste"});
  loop_root = is({"Loop-root Mangrove"});
  mangrove = loop_root || is({"Red Mangrove", "Rhizophora racemosa"});
  grey_mangrove = is({"Grey Mangrove", "Black Mangrove"});
  redbud = is({"Eastern Redbud"});
  chain = is({"Golden Chain Tree"});
  pohutukawa = is({"Pōhutukawa"});
  palo = is({"Blue Palo Verde"});
  silk = is({"Persian Silk Tree"});
  fever = is({"Fever Tree"});
  quadrijuga = name_ == "Polylepis" || name_.starts_with("Polylepis ");
  andean = quadrijuga || is({"Andean Polylepis"});
  rhodo = is({"Himalayan Rhododendron"});
  sea_grape = is({"Sea Grape"});
  argan = is({"Argan Tree"});
  apple = is({"Apple Tree"});
  orange = is({"Sweet Orange"});
  lenga = is({"Lenga Beech"});
  babul = is({"Babul"});
  jujube = is({"Ber Tree"});
  hingot = is({"Hingot"});
  tingle = is({"Red Tingle", "Yellow Tingle"});
  boab = is({"Australian Boab"});

  pillared = is({"Hippo Fig"}) && p.habit != "uprooted";
  stilts = is({"Walking Palm", "Iriartea deltoidea"});
  zigzag = is({"Ber", "Gugal", "Kawakawa"});
  layered = white_pine || black_pine || deodar || cedar || is({"Japanese Maple"});
  narrow = p.spread < 0.2;
  domed = (crown && crown->is_domed) || black_pine || stone || bristle || yew || cedar || coast || jack || is({"Scots Pine"});
  plank = kapok || fig || tualang ? 1 : is({"Water Tupelo"}) ? 0.12 : crown ? crown->buttress : 0;
  swept = p.habit == "windswept";
  is_grounded = hasSurfaceRoots(name_, p.habit);
  is_woody = is({"Serviceberry", "Common Ninebark", "American Elderberry", "Winterberry", "Black Chokeberry", "Staghorn Sumac", "Black Cherry"});
  has_canes = is_woody && p.shape == "bloom" && (bush || is({"Serviceberry", "Staghorn Sumac"}));
}

}  // namespace treegen
