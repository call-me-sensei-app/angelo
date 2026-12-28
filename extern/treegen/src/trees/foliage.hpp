// The leaves of a tree as cards: single blades, and how they sit on shoots. Ported from `blade`, `spray`, `plume`,
// `flowers`, `scales`, `rosette` and `fanBlade` in grow.js, and from shoot-layout.js and autumn.js.
#pragma once
#include <functional>
#include <optional>

#include "kind.hpp"
#include "../table.hpp"
#include "leaves.hpp"
#include "wood.hpp"

namespace treegen {

// How a tree answers when somebody makes it taller or smaller than usual: `heightResponse` in height.js. All are
// factors, but `buds`, which is the share of shoots that are added.
struct HeightResponse {
  double lateral = 1, blade = 1, spacing = 1, buds = 0;
};

// Turns leaves golden and red, patch by patch, from the outside in.
class AutumnColours {
 public:
  AutumnColours(const Recipe& recipe, const Noise& noise, double mix, bool is_mixed);
  void apply(const V3& base, double roll, double shade, Colour& tint) const;

 private:
  const Recipe& p_;
  const Noise& noise_;
  double mix_;
  Colour mean_, atlas_, gold_, late_;
};

// Flowers with a design of their own: `treeFlower`.
struct Flowering {
  Flowering(const Row& design, const Recipe& recipe);
  struct Shoot {
    Limb line;
    double count, from, to;
    V3 cluster;
  };

  const Row& design;
  double rate, size, half_width;  // of the heads. How many and how large still depends on `density` and `leaf_size`,
                                  // which change with the height of the tree after this
  double outer, light;            // how much they keep to the surface of the crown, and how bright models are
  Random random;
  std::vector<Shoot> waiting;     // until the whole crown is known
};

class Foliage {
 public:
  // `leaf_size` is the size before the height of the tree was taken into account.
  Foliage(const Recipe& recipe, const Kind& kind, const Noise& noise, const HeightResponse& response, double leaf_size);

  // One card with a crease along its middle. Its normal leans away from `cluster`, the middle of its spray.
  // `tile` chooses between two pictures of flowers.
  void blade(const V3& base, V3 dir, V3 side, double size, const V3& cluster, double tint) {
    blade(base, dir, side, size, cluster, tint, width, false);
  }
  void blade(const V3& base, V3 dir, V3 side, double size, const V3& cluster, double tint, double half_width, bool is_blossom,
             int tile = -1);
  // Turns the straight blade that was drawn last into an arc that tightens towards its tip, with both flanks raised
  // into a channel: `bendBlade` in coast-models.js.
  void bend(double size, const V3& dir, const V3& side, double turn, double fold);
  // A card with a flower or fruit of a shrub, with a normal of its own: `bloomCard`. `cup` lifts its rim towards the
  // viewer, and `round` turns the normals of the two flanks.
  void bloom(const V3& base, const V3& dir, const V3& side, double size, double half_width, int tile, double tint,
             const V3& normal, double cup, double round);
  // The pleated leaf of a fan palm.
  void fan(const V3& base, const V3& dir, const V3& side, double size, double shade, bool is_dry = false);

  // Leaves along a shoot.
  // `extent` makes the shoots of a conifer smaller, for the top of its crown.
  void spray(const Limb& line, const V3& cluster, double tint, double multiplier = 1, double start = 0, double extent = 1);
  // Long stamens at the end of a shoot.
  void plume(const V3& tip, const V3& cluster, double tint);
  // Flowers along a branch, or strings of them that hang from it.
  void flowers(const Limb& line, const V3& cluster, double tint);
  // Whole heads of flowers with a design of their own, about `count` of them between two places on a limb. With
  // `radius` they sit on its bark.
  void heads(const Limb& line, double count, double from, double to, const V3& cluster,
             const std::function<double(double)>& radius = {});
  // Grows those that had to wait for the rest of the crown.
  void openShoots();
  // The overlapping leaves of araucarias.
  void scales(const Limb& line, double tint);
  // Sword leaves around the end of an arm. The old ones are dry and hang.
  void rosette(const V3& origin, double tilt, double angle);

  double j() { return random() * 2 - 1; }
  Random random;
  Batch batch;
  int leaves = 0;
  const Limb* trunk = nullptr;  // has to be there before any flowers

  const LeafProfile profile;
  double scale;                   // a tenth of the height of the tree
  double width;                   // half the width of a leaf for its length
  int rows;                       // of corners along a leaf
  const Shoot* conifer;           // nothing for broadleaved trees
  bool has_native_boughs;         // a conifer with its own needles
  const Row* blossoms;            // the design of its flowers, which grow on streams of their own
  bool is_mixed, is_fruit, has_plumes, has_curved_fans;
  std::string_view organ;
  int fan_ribs, fan_rows;
  bool is_paddle;                 // the leaves of the traveller's tree, large enough to be torn into strips
  int blade_rows, blade_columns;  // most leaves have `rows` rows and a crease in the middle
  std::optional<double> adult_gum_length;
  const double gum_scale;

  // The length of the needle shoots of a conifer.
  double shootLength() const { return treegen::shootLength(p_.height, leaf_size_, *conifer); }
  // How many corners the first leaf has. All leaves have as many.
  uint32_t cornersPerLeaf() const { return uint32_t(has_curved_fans ? (fan_ribs + 1) * fan_rows : (blade_columns + 1) * blade_rows); }

 private:
  // Needles of a conifer stand along both flanks of a shoot.
  struct Bank {
    V3 flank{}, normal{}, chord{};
    double size = 0, phase = 0;
  };
  Bank bank(const Limb& line, const V3& chord, double phase) const;
  double place(const Bank& bank, const Limb& line, size_t segment, int i, double t, V3& dir, V3& side);
  double burst(const Bank& bank, const V3& tangent, int i, double t, V3& dir, V3& side);

  void placeHeads(const Limb& line, double count, double from, double to, const V3& cluster,
                  const std::function<double(double)>& radius);

  const Recipe& p_;
  const Kind& kind_;
  HeightResponse response_;
  double leaf_size_;
  bool is_detailed_;      // leaves are replaced by modelled ones up close
  bool has_own_organ_, is_bloom_, has_flower_shape_, has_organ_atlas_, is_axillary_, is_gum_, is_gum_blossom_, has_bank_;
  bool is_opposite_gum_ = false;
  double spray_share_;    // how many leaves are drawn as a whole twig
  double bare_;           // the share of leaves that are missing while it flowers
  Colour leaf_colour_, tip_colour_;
  std::optional<AutumnColours> autumn_;
  std::optional<Flowering> flowering_;
  Random organ_random_, spray_random_, bare_random_;
  std::optional<double> spray_t_;  // where on a shoot the leaf stands that `spray` is placing
};

}  // namespace treegen
