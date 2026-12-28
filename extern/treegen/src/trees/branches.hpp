// Ordinary branches: each with forks, shoots on the forks and leaves on the shoots. Most trees are made of these.
// Ported from the long loop in `growBase` of grow.js.
#pragma once
#include <optional>
#include <vector>

#include "crowns.hpp"

namespace treegen {

// The yearly storeys of a conifer, with a different number of branches in each: `branchTiers` in shoot-layout.js.
struct Storey {
  double t, angle;
};
std::vector<Storey> branchStoreys(const Recipe& recipe);

class Branches {
 public:
  // `stem_angles` are the directions of the stems of a thicket, the first being upright, or empty. `lateral_height` is
  // the height that side branches are made for, see HeightResponse.
  Branches(Grower& grow, const Limb& trunk, const std::vector<Limb>& leaders, const std::vector<double>& stem_angles,
           const HeightResponse& response, double lateral_height);

  // Grows branch `i` in direction `a`, from a fork of the scaffold if there is one. `u` is its height in the crown.
  void grow(int i, double u, double a, const std::optional<Scaffold::Fork>& fork);
  // Closes a crown that ends in a point with one upright shoot, after all branches.
  void growTip();

  // Storeys, if the tree has them.
  const std::vector<Storey>& storeys() const { return storeys_; }
  static int shootsPerFork(const Kind& kind);

 private:
  struct Branch {
    int i;
    double u, a;
    const std::optional<Scaffold::Fork>& fork;
    double length, radius;
    double tip_scale;       // smaller for the last branches below a pointed top
    int stem;               // of a thicket, or -1
    bool is_highest, is_last;  // on its leader, or on its stem of a thicket
  };
  // Where a branch of a thicket belongs. Each stem ends in a branch of its own, and the outer ones clothe their side.
  struct Place {
    int stem = -1, order = 0;
    bool is_highest = false, is_last = false;
    double spread = 0, rung = 0;  // `rung` is its rank on its own stem, staggered between the stems
  };
  Place placeOf(int i) const;
  double tipScale(double y) const;
  void clotheTip(const Limb& leader, double radius, const V3& base);

  double reachShare(double u, double a, double tier) const;
  double rise(double u, double a, double base, double reach, double tier);
  double arch(double u, const std::optional<Scaffold::Fork>& fork);
  double forkStart(const std::optional<Scaffold::Fork>& fork) const;
  V3 forkStep(const Branch& branch, int f, int forks, double v, double phi, double extension, const V3& anchor);
  V3 twigStep(const Branch& branch, double v, double q, double heading, double length, const V3& origin);
  void hangRoots(const Limb& main, double u);
  void thorns(const Limb& branch, double phi);
  void growFork(const Branch& branch, const Limb& main, int f, int forks);
  void growShoots(const Branch& branch, const Limb& fork, int f, int forks, double v, double phi, double extension,
                  double radius);
  void dress(const Branch& branch, const Limb& shoot, const V3& cluster, double light, double heading, int m);

  double r() { return grow_.r(); }
  double j() { return grow_.j(); }

  Grower& grow_;
  const Recipe& p_;
  const Kind& kind_;
  const Limb& trunk_;
  const std::vector<Limb>& leaders_;
  const std::vector<double>& stem_angles_;
  HeightResponse response_;
  double lateral_height_;
  std::vector<Storey> storeys_;
  double fruit_rate_;   // of its shoots that bear one
  double dome_;         // `crownDome`
  std::optional<CrownShell> shell_;
  double crown_top_;
  bool is_spired_;      // a crown that closes in a point
  bool has_bole_;       // a bottle trunk
  bool is_native_;      // a conifer with its own needles
  bool is_detailed_;    // leaves are modelled
  bool is_cherry_, is_sassafras_, is_norway_, is_trumpet_, is_cannonball_, is_andean_oak_, is_tawa_, is_mango_, is_tupelo_,
      is_sweetgum_, is_southern_magnolia_, is_tamarack_;
};

}  // namespace treegen
