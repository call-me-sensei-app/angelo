// Tables of numbers and words about every species, see tools/tables.mjs.
#pragma once
#include <optional>
#include <span>
#include <string>
#include <string_view>
#include <unordered_map>
#include <vector>

namespace treegen {

// What is known about one species. Things inside of things are written with a dot: "habit.root".
class Row {
 public:
  explicit operator bool() const { return !cells_.empty(); }
  bool has(std::string_view name) const { return find(name) != nullptr; }
  // The same as `row.name ?? otherwise` in JavaScript.
  double number(std::string_view name, double otherwise = 0) const;
  std::optional<double> maybe(std::string_view name) const;
  // Empty if there is none.
  std::string_view text(std::string_view name) const;
  bool is(std::string_view name, std::string_view word) const { return text(name) == word; }
  // Numbers of a list.
  std::vector<double> numbers(std::string_view name) const;
  // A thing inside of this one: `row.name` in JavaScript, or an empty row.
  Row part(std::string_view name) const;

  struct Cell {
    std::string_view name, word;
    double number;
    bool is_text;
  };
  std::span<const Cell> cells() const { return cells_; }

 private:
  friend class Table;
  const Cell* find(std::string_view name) const;
  std::vector<Cell> cells_;
};

class Table {
 public:
  explicit Table(std::span<const char* const> lines);
  // An empty row if the name is unknown.
  const Row& operator[](std::string_view name) const;
  const std::vector<std::string_view>& names() const { return names_; }

 private:
  std::unordered_map<std::string_view, Row> rows_;
  std::vector<std::string_view> names_;
};

namespace tables {

const Row& recipes(std::string_view species);
const std::vector<std::string_view>& species();  // their names. The first one is `woody`, which is none
const Row& limits(std::string_view kind);      // tree, shrub, flower, fern, crop, grass, nature or rock
const Row& nature(std::string_view species);   // `nature` in nature/catalog.js
const Row& shrubs(std::string_view species);   // `shrubs` in plants/catalog.js
const Row& woody_shrubs(std::string_view species);  // `woodyShrubs` in plants/woody.js
const Row& cover(std::string_view species);    // `cover` in plants/catalog.js
const Row& country_flowers(std::string_view species);  // `countryFlowers` in plants/countries/index.js, only the form
const Row& plant_kind(std::string_view species);  // `plantKind` in plants/catalog.js, as "value"
const Row& leaf_profiles(std::string_view species);  // `foliageProfiles` in foliage.js
const Row& shrub_leaves(std::string_view species);   // `shrubLeaves` in plants/shrub-styles.js
const Row& shrub_styles(std::string_view species);   // `shrubStyles` there: how its flowers and fruit look
const Row& shrub_habits(std::string_view species);   // `shrubHabits` there: how its stems differ from others
const Row& broadleaves(std::string_view species);    // crown and blade in plants/broadleaves.js
const Row& evergreens(std::string_view species);     // which species plants/evergreens.js knows
const Row& crowns(std::string_view species);         // `woodlandCrowns` in plants/woodlands.js
const Row& scaffolds(std::string_view species);      // `australianCrowns` in plants/australian-trees.js
const Row& fronds(std::string_view species);         // `fronds` in plants/fronds.js
const Row& bark_sheets(std::string_view species);    // `skins` in plants/sheet-bark.js
const Row& bark_flakes(std::string_view species);    // `flaked` there: colours of old, fresh and worn skin
const Row& bark_plates(std::string_view species);    // `planes` there, with the same colours
const Row& bark_canes(std::string_view species);     // `canes` there: scars of leaves, and how dark they are
const Row& tree_flowers(std::string_view species);   // `flowers` in tree-flowers.js, with `flowerOrgans` as `own`
const Row& tree_fruit(std::string_view species);     // `specs` in plants/tree-fruit.js
const Row& timbers(std::string_view kind);           // `timbers` in cut-wood.js: what cut wood looks like
const Row& timber_of(std::string_view species);      // which of them a species has, as "value". Nothing for plain wood
const Row& country_trees(std::string_view species);  // shape in plants/countries/index.js
const Row& seed_heads(std::string_view species);     // `seedHeads` in plants/seed-heads.js
const Row& leafy_shoots(std::string_view species);   // `leafyShoots` in plants/seed-heads.js
const Row& tussocks(std::string_view species);       // `tussocks` in plants/seed-heads.js
const Row& wild_plans(std::string_view species);     // `wildPlans` in plants/wild-plans.js

}  // namespace tables
}  // namespace treegen
