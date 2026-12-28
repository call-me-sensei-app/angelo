// The ways in which a crown can be built. Each function grows one branch with all that is on it.
#pragma once
#include <optional>

#include "foliage.hpp"
#include "wood.hpp"

namespace treegen {

// What a branch needs to grow.
struct Grower {
  const Recipe& p;
  const Kind& kind;
  Wood& wood;
  Foliage& leaves;
  Random props;  // for the roots that some figs send down, apart from the rest of the tree

  double r() { return wood.r(); }
  double j() { return leaves.j(); }
};

// The outline of a rounded crown: `crownShell` in plants/woodlands.js. Points outside of an egg are drawn back to its
// surface. The widest part is below the middle, and the skirt narrows towards the lowest branch. A flat crown reaches as
// far, but gathers its branches in one high layer.
class CrownShell {
 public:
  CrownShell(const Recipe& recipe, const Limb& trunk, bool is_flat);
  // Where a branch in the direction `a` ends. Spreads them evenly, from the skirt to the top.
  V3 limb(double a, double u, double jitter) const;
  V3 trim(const V3& point, double limit = 1) const;

 private:
  V3 axis_;
  double top_, middle_, wide_, depth_;
  bool is_flat_;
};

// A stem below a branch or trunk that has reached the ground: hangRoots in branches.cpp.
void growPillar(Grower& grow, const Node& top, const V3& foot, double girth);

// --- Scaffolds: several leaders that share a crown (scaffold.cpp) ---------------

class Scaffold {
 public:
  Scaffold(Grower& grow, const Limb& trunk);

  struct Fork {
    Node base;
    double direction, reach, rise;
    double edge;    // how far out it begins, from 0 to 1
    double radius;  // as a share of that of the trunk
    bool is_gum, is_last;  // `is_last` for the highest one of its leader
  };
  // Where branch `i` leaves its leader. Draws random numbers, so call it once per branch and in order.
  Fork branch(int i, double angle);

 private:
  struct Leader {
    Limb path;
    double angle, radius, end_ratio = 0, weight = 0;
  };
  void growGum(const Limb& trunk);
  void growWoodland(const Limb& trunk);
  double r() { return 2 * random_() - 1; }  // for eucalypts, apart from the rest of the tree

  Grower& grow_;
  const LeaderForm& form_;
  Random random_;
  std::vector<Leader> leaders_;
  double phase_ = 0, gap_ = 0, split_;
  struct Slot {
    int leader, order;
  };
  std::vector<Slot> slots_;
  std::vector<int> counts_;
};

// --- Branch `i` of a crown, in the direction `a`. `u` is how far up it is --------

void growShrubStem(Grower& grow, const Limb& trunk, int i, double a);                // shrubs.cpp
void growCane(Grower& grow, const Limb& trunk, int i, double a);                     // canes.cpp
void growMontereyBranch(Grower& grow, const Limb& trunk, double a, double u);        // coast.cpp
void growPollard(Grower& grow, const Limb& trunk, double a, double u);               // coast.cpp
void growStump(Grower& grow, const Limb& trunk, double a, double u);                 // coast.cpp
// The frond or fan of a palm. `lateral_height` is the height that its fronds are made for.
void growFrond(Grower& grow, const Limb& trunk, const std::vector<Limb>& leaders, int i, double a, double u, double lateral_height);  // palms.cpp
void growTreeFern(Grower& grow, const std::vector<Limb>& stems, int i, double a);     // tree_ferns.cpp
void growAraucaria(Grower& grow, const Limb& trunk, int i, double offset, double u);  // rosettes.cpp
void growRosetteArm(Grower& grow, const Limb& trunk, double a, double u);             // rosettes.cpp
// Old stems of a cabbage tree with a single broad tuft carry one or two smaller ones.
void growOffset(Grower& grow, const Limb& trunk, int i, double a, double u);          // rosettes.cpp

// The crowns with a skeleton of their own, all branches at once: bare_crowns.cpp.
void growBareCrown(Grower& grow, const Limb& trunk, const std::vector<Limb>& stems);

}  // namespace treegen
