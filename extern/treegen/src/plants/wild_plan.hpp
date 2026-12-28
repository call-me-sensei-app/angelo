// Wild flowers that are described by a plan of their own instead of a shared template: basal leaves, stem leaves, an
// inflorescence and one flower. Ported from plants/wild-plan.js and plants/wild-plans.js.
#pragma once
#include "plants/wild_organs.hpp"
#include "table.hpp"

namespace treegen {

// What a plan knows about a leaf or leaflet with one blade. It is a plate if it has an outline.
struct BladePlan {
  double length = 0, width = 0.01, pitch = 0.4, stir = 0.3, droop = 0.6, roll = 0.5, stalk = 0;
  std::string_view colour{};  // if it is not that of the recipe
  std::vector<OutlinePoint> outline{};
  StripStyle strip{};
  PlateStyle plate{};
};

struct LeafPlan {
  BladePlan blade;
  double petiole = 0, uneven = 0, stand = 0.9, scatter = 0.5, arch = 0.35;
  std::optional<double> girth{};
  std::string_view stalk_colour{};
  // A leaf with leaflets: around the end of its petiole if there is a `fan`, else along an arching stalk.
  std::optional<BladePlan> leaflet{};
  int fan = 0, pairs = 3, rank = 1, inner = 3;
  double pitch = 0.6, droop = 0.7, roll = 0.4, start = 0.35, angle = 1.1, branch = 0.45;
  bool is_ternate = false, is_even = false;
};

struct RingPlan {  // of petals
  int count = 0;
  double width = 0, length = 1, shift = 0, from = 0.05, ragged = 0.1, stir = 0.12, first = 0.35, last = 0.1, roll = 0;
  std::string_view colour{};
  StripStyle strip{};
};

struct BodyPlan {  // a width, a height and a colour
  double width = 0, height = 0;
  std::string_view colour{};
};

class WildPlant;
struct FlowerPlace {
  V3 base, axis;
  Frame around;
  double spin, r;
};
struct HeadPlace {
  const std::function<V3(double)>& point;  // along the stem
  V3 axis;
  double angle, size;
};
using FlowerDraw = void (*)(WildPlant&, const FlowerPlace&);
using HeadDraw = void (*)(WildPlant&, const HeadPlace&);

struct FlowerPlan {
  double radius = 0;
  FlowerDraw draw = nullptr;  // what only this flower has
  struct Calyx {
    std::string_view colour;
    std::vector<Turned> rows;
    LatheStyle lathe;
    RingPlan ring;
  };
  std::optional<Calyx> calyx{};
  std::vector<Turned> tube{};
  LatheStyle tube_style{};
  std::vector<RingPlan> petals{};
  std::optional<BodyPlan> button{}, disc{}, pistil{};
  int disc_florets = 26;
  struct Stamens {
    int count;
    double length, spread, fat, thin, stretch;
    bool is_ring;
    std::string_view colour, anther;
  };
  std::optional<Stamens> stamens{};
  BodyPlan bud{0.22, 0.42}, fruit{0.22, 0.24};
};

struct HeadPlan {
  std::string_view type;
  HeadDraw draw = nullptr;
  int count = 0, arms = 0, rays = 0, whorl = 1;
  double length = 0, reach = 0, cluster = 0;
  double low = 0.1, pack = 0.7, loose = 0.25, sag = 0, raise = 0, hub = 0;  // umbels
  double nod = 0, lean = 0.45, crook = 0.03, from = 0.6, one_sided = 0, buds = 0.2, taper = 0.35, shrink = 0.5;
  double depth = 0.08, dome = 0.25, bulge = 0, open = 0.95, flat = 0.7, radiate = 0, radiate_width = 0.42;
  double stagger = 0.04, stir = 0, fall = 0, bare = 0.35, closed = 0.12;
  std::optional<double> girth{}, tilt{}, rise{}, bud_rise{}, face{}, lift{};
  bool is_even = false, has_rays = true;
  std::string_view colour{}, stalk{};
  std::optional<RingPlan> bracts{};
  double bract_radius = 0;
  std::optional<BladePlan> bract{};
};

// Draws the parts of one plant. The functions of single species use it as well.
class WildPlant {
 public:
  WildPlant(const Recipe& recipe, const Row& cover, const Row& plan, Sink& sink, Random& random, bool is_picture);
  void draw();

  // Numbers around one that vary with the recipe.
  double vary(double range = 0.3) { return 1 + (random() - 0.5) * range * p_.variation; }
  // One flower of the species. Returns its mouth.
  V3 flower(const V3& base, const V3& axis, double spin, double size, bool is_open = true);
  // An umbel on a stalk that leaves the stem.
  void stalked(const V3& node, double angle, double length, const HeadPlan& head, double size);

  Organs organs;
  Random& random;
  bool in_bud, in_seed;
  Colour green, petal, stem;

 private:
  void blade(const V3& base, const V3& direction, const BladePlan& plan, double size, const V3& normal = up);
  void compound(const V3& base, double angle, const LeafPlan& plan, double size);
  void leaf(const V3& base, double angle, const LeafPlan& plan, double size = 1);
  void petals(const V3& base, const V3& axis, double spin, double r, const RingPlan& ring, const Colour& usual,
              bool is_open);
  void centre(const V3& base, const V3& axis, const Frame& around, double r);
  void pedicel(const V3& node, double angle, double length, double rise, double size, bool is_open,
               const HeadPlan& head);
  void umbel(const V3& node, const V3& axis, double angle, const HeadPlan& head, double size);
  void head(const HeadPlace& place, const HeadPlan& head);
  void single(const HeadPlace& place, const HeadPlan& head);
  void raceme(const HeadPlace& place, const HeadPlan& head);
  void corymb(const HeadPlace& place, const HeadPlan& head);
  void doubleUmbel(const HeadPlace& place, const HeadPlan& head);
  void cyme(const HeadPlace& place, const HeadPlan& head);
  void panicle(const HeadPlace& place, const HeadPlan& head);
  void basalLeaves(double phase, double root, double density);
  void drawStem(double phase, int index, int count, double root, double splay);

  const Recipe& p_;
  const Row& plan_;
  double height_, fade_, width_;
  Colour twig_;  // of the stalks in a head
  double girth_;
  FlowerPlan flower_;
  std::optional<HeadPlan> head_, arm_head_;
  struct StemLeaves {
    LeafPlan leaf;
    int count, whorl;
    std::optional<double> at;
    double from, to, jitter, taper, ranked, twist;
  };
  std::vector<StemLeaves> leaves_;
};

// The functions that belong to one species. `path` is the place in its plan.
const Shade& wildShade(std::string_view species, std::string_view path);
FlowerDraw wildFlowerDraw(std::string_view species);
HeadDraw wildHeadDraw(std::string_view species);

// Draws a species that has a plan.
void drawWildPlan(const Recipe& recipe, const Row& cover, Sink& sink, Random& random, bool is_picture);

// How far a species reaches beyond its spread in the catalogue. Its cards widen as much.
inline double cutoutReach(std::string_view species) { return tables::wild_plans(species).number("girdle", 1); }

}  // namespace treegen
