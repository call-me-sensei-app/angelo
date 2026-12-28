// The wood of a tree: limbs that grow out of one another, joined where they meet. Ported from `limb` in grow.js,
// from junction.js, trunk-base.js, peeling.js and surface-roots.js.
//
// The first limb is the trunk. Every limb is a grid of corners, ring after ring, with its own texture along it.
#pragma once
#include <functional>
#include <optional>
#include <vector>

#include "../mesh.hpp"
#include "../recipe.hpp"
#include "bark.hpp"
#include "condition.hpp"
#include "cut_wood.hpp"
#include "kind.hpp"

namespace treegen {

inline V3 radial(double angle) { return {std::cos(angle), 0, std::sin(angle)}; }

// A place that something can grow from. It knows the limb that it lies on, so that the two can be joined.
struct Node : V3 {
  Node() = default;
  Node(const V3& at) : V3(at) {}  // in the open
  Node(const V3& at, int limb, double t) : V3(at), limb(limb), t(t) {}
  int limb = -1;
  double t = 0;
};

// Roots that stand in the ground with one end: props that thicken towards the soil, breathing roots that come up
// from it, and stilts that go down to it.
enum class Landing { none, base, up, down };

struct Limb {
  std::vector<V3> points;
  int id = 0;

  Node at(double t) const;  // from 0 at its foot to 1
  Node end() const { return {points.back(), id, 1}; }
  const V3& operator[](size_t i) const { return points[i]; }
  size_t size() const { return points.size(); }
};

class Wood {
 public:
  Wood(const Recipe& recipe, const Kind& kind, const Noise& noise);

  // Grows a limb from `origin` by `delta`. `level` is 0 for the trunk, 1 for branches, 2 for forks and 3 for
  // shoots. It arches upwards by a share of its length and is as thick at its end as `end_ratio` says.
  Limb limb(const Node& origin, const V3& delta, double radius, int segments, int sides, int level, double arch = 0,
            double end_ratio = 0, bool is_thorn = false, Landing landing = Landing::none);
  // The same along a path that is known already.
  Limb rope(std::vector<V3> points, double radius, int sides, int level, double end_ratio);
  // Draws the random numbers of a limb that does not grow.
  void skipLimb(int segments);
  // Roots that run along the surface. Draws as many random numbers as a limb.
  void surfaceRoot(const V3& origin, const V3& delta);

  // Curling sheets of bark, after everything else has grown: `peelBark`.
  void peel();
  // Woody knobs and the needles of palms, `growThorns`, and the prickles of the sandbox tree, `spikeTrunk`.
  void growArmour();
  void growPrickles();
  // Turns the limb that grew last into a splinter of bare wood.
  void splinter();
  // Closes the ends of limbs that do not end in a point.
  std::vector<Cap> closeTips();
  // Whether a corner lies in the picture of cut wood.
  std::vector<char> cut_corners;

  double r() { return random() * 2 - 1; }
  Random random;
  Batch batch;
  // Where fruit can hang, in the order of growth: the ends of forks and shoots, and the bark of trunk and branches.
  struct Support {
    uint32_t start;  // its first corner
    int sides, segments;
    double top;      // how high its end is
  };
  std::vector<V3> shoot_ends;
  std::vector<Support> supports;

 private:
  struct Trunk {
    std::vector<V3> path;
    int sides = 0;
  };
  struct Surface {  // a place on the trunk
    V3 position, normal, tint;
  };
  struct Junction;
  struct Tip {
    uint32_t rim;
    int sides;
    int cut;  // 0 for closed ends in the bark of their sides, 1 for open ones and 2 for that of the trunk
    V3 direction, u, v, centre;
    double phase, tile_height;
  };
  struct Section {  // of a root
    V3 centre;
    double half_width, height;
  };

  struct Shape {
    double radius, end_ratio;
    int sides, level;
    bool is_thorn = false, is_rope = false;
    Landing landing = Landing::none;
  };
  Limb build(const Node& origin, std::vector<V3> points, double phase, const Shape& shape);
  // Takes the normals of flutes and fins at the foot of the trunk from its faces.
  void facet(double foot);

  std::vector<V3> course(const V3& origin, const V3& delta, int segments, int level, double arch, bool is_root, double& phase);
  double boleRadius(double radius, double t) const;
  std::vector<V3> resample(const std::vector<V3>& points, int segments) const;

  Surface surface(double row, double column) const;
  std::optional<Junction> junction(double t, const std::vector<V3>& points, double radius) const;
  void fit(const Junction& join, uint32_t start, int sides, const std::vector<V3>& points, double tile_height);

  struct RootStyle;
  double rootCollar(V3& direction) const;
  std::function<double(double)> rootWall(const V3& direction) const;
  std::vector<Section> traceRoot(const V3& base, const V3& direction, double length, double width, const RootStyle& style);

  const Recipe& p_;
  const Kind& kind_;
  const Noise& noise_;
  std::optional<BarkField> relief_;  // of the trunk, for coarse bark
  bool has_bands_;                   // of paper or rings, which must not be bent
  bool is_girdled_;                  // all bark whose marks run around the stem
  bool is_shedding_;                 // the smooth bark of eucalypts
  bool is_swollen_;                  // well above the soil
  bool is_tight_;                    // too smooth for the ripples of the trunk to show
  Colour young_;                     // the colour of young bark as a factor
  Trunk trunk_;
  int limbs_ = 0;
  std::vector<Tip> tips_;
  void layCut(uint32_t corner, const std::array<double, 2>& spot);
  std::optional<CutChart> chart_;  // for trees that have open ends
  int last_segments_ = 0, last_sides_ = 0;  // of the limb that grew last
  // Roots have streams of their own, so that more or fewer of them leave the crown alone.
  Random root_random_, root_relief_, root_forks_;
  int roots_ = 0, shallow_root_ = 0;
};

// How thick a limb is at `t`, to keep what grows on it thinner than itself.
double taperRadius(double base, double t, int level, double tip);
// The thickest child that fits. Its collar makes it 1.28 times as thick at its foot.
inline double childCap(double parent, double share = 0.9) { return parent * share / 1.28; }
// The branches of eucalypts thin out faster.
double gumRadius(double radius, double t, int level, double tip, double end_ratio = 0);
// The outline of the stem of a tree fern of New Zealand, which roots make thicker towards the ground.
double fernBole(std::string_view species, double t);

// Buttresses. Some fins run out further than their neighbours, and the columns of the trunk crowd on their crests.
inline constexpr int fins = 7;
struct Fin {
  double wave, reach;
};
Fin finAt(double angle, double t, double phase);
double finColumn(double angle, double t);
// The way back from a direction to its column.
double finAngle(double angle, double t);

}  // namespace treegen
