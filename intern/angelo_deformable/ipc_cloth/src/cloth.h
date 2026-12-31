// SPDX-License-Identifier: MIT OR Apache-2.0
// A cloth library. SI units throughout.
#pragma once
#include "base.h"
#include <array>
#include <functional>
#include <iosfwd>
#include <memory>
#include <string>

namespace cloth {
using Tri = std::array<int, 3>;

// Per unit width of sheet, as textile tests report them.
struct Fabric {
  double density = 0.15;         // kg/m2
  double warp = 2000, weft = 2000; // N/m, force per width per strain
  double shear = 40;             // N/m per unit of f1.f2
  double bendWarp = 1e-5, bendWeft = 1e-5; // N m, a strip cut along each
  bool flat = false; // wants to lie flat. Otherwise folds in Scene::rest are kept
  double friction = 0.4;         // cloth on cloth, between two fabrics see Scene::between
  double grip = 1;               // times that of a body
  double thickness = 1e-3;       // m, distance two resting layers keep
  double drag = 0;               // 1/s, still air
  double damping = 0;            // s, material viscosity over stiffness
  // Kawabata's LT, energy to reach `load` over that of a straight line. Below 1
  // cloth is soft at first and stiffens; warp and weft are then the means up to there.
  double linearity = 1, load = 490; // -, N/m
};

// What presses on a cloth from step to step.
struct Load {
  // N/m2 on cloth that faces it, less by the cosine when it is turned, always square
  // to the cloth. It pushes on however fast the cloth goes: a wind as in Blender.
  V3 push;
  double pressure = 0; // Pa, inside above outside
  // Closed pieces hold what fills them: it presses with pressure + gas (V0/V - 1), V0 their
  // volume at the start, so more when they are squeezed. 0: with `pressure` whatever they do.
  // Air in thin cloth: 101325 + pressure, all there is inside. The less, the softer.
  double gas = 0;     // Pa
  double filling = 0; // kg/m3 heavier than outside, in closed pieces
  double more = 0;    // Pa on top of pressure in closed pieces alone, as when more gas is put in than fits
};

// What solids are made of.
struct Stuff {
  double density = 1000;  // kg/m3
  double young = 1e4;     // Pa, for small strains
  double poisson = .49;   // below 1/2. Rubber, jelly and flesh hold their volume to well under a percent. The one place where this stands
  double damping = 0;     // s, material viscosity over stiffness
  double size = 0;        // m, side of the cubes in it. 0: as the skin needs
  double shrink = 1;      // size of its shape at rest against Scene::rest, which the cubes are cut from. The mass stays
};

// How far apart the sides of a tear start, against the cloth's thickness.
inline constexpr double ajar = .05;

struct Scene {
  // Cloth points come first, then body points.
  int cloth = 0;
  std::vector<V3> rest;      // free of tension, also the starting position
  std::vector<V3> start;     // of cloth points, if they start elsewhere
  std::vector<double> shrink; // size of the rest shape of each triangle, none: 1
  std::vector<V3> times;      // how many times its fabric's stiffness a triangle has along the threads, in shear and in bending, none: 1
  std::vector<char> pinned;  // cloth points that follow a given path
  std::vector<double> tie;   // N/m, others are drawn to theirs by a spring. None: 0
  std::vector<char> ghost;   // of each triangle what goes through it: 1 its own fabric or solid, 2 bodies, 4 other fabrics and solids. None: 0.
                             // Points and edges are in contact as long as one triangle at them is
  std::vector<int> twin;     // cloth points with the same number were one before the cloth tore there. None: none were
  std::vector<int> weld;     // of cloth points: the first of those that are one, see Lids. None: each is one of its own
  bool exact = false;        // some triangles are left from cutting: bending is computed in full numbers all the way
  std::vector<Tri> sheet;    // cloth triangles
  std::vector<V3> grain;     // warp direction of each triangle at rest
  std::vector<int> fabric;   // of each triangle
  std::vector<Fabric> fabrics;
  std::vector<double> between; // friction of each fabric on each, row by row, below 0: they go through each other. None: the root of the product of theirs
  std::vector<Tri> body;
  int bodyNumber = 0;          // another one is another body, see Solver::load
  double bodyThickness = 1e-3; // added to the cloth's own, both halved
  std::vector<double> layer;   // the same for each body point, if they differ
  std::vector<std::array<double, 2>> away; // m that each fabric stays from bodies, and how much of half the body's thickness on top of it. None: half its own, and 1
  double bodyFriction = 0.4;
  std::vector<double> grip;    // the same for each body point, if they differ
  V3 gravity{0, 0, -9.81};
  V3 wind;             // m/s, may be changed between steps, see Solver::wind
  double air = 0;      // kg/m3, 1.2 outdoors. 0: no air but Fabric::drag
  std::vector<Load> loads{1}; // the same for all, or one a fabric. A piece holds the filling of its first triangle's
  std::vector<char> settle; // cloth points whose rest shape has jumped: what springs into it keeps no speed. Empty: none
  std::vector<double> blown; // share of the pressure that each triangle feels, none: 1
  // Cloth points sewn together. Each thread is drawn in from the start, in
  // about the time that things need to fall as far, and with no more force than
  // `sewing` and its own `thread`, so it stays open where something is in between or the piece is too
  // small. Once closed it is knotted and holds like a strip of the cloth itself.
  std::vector<std::array<int, 2>> seams;
  double sewing = 490; // N per m of seam, the highest load that fabrics are tested at
  std::vector<double> thread; // N, the most that each draws with, none: no limit of its own
  struct Strut { int a, b; double length, pull, push, damping = 0; }; // m, N/m when longer and when shorter, N s/m along it
  std::vector<Strut> struts;
  // Nets: points with a mass and struts between them. `net` triangles, those before the skins of solids, weigh nothing and hold
  // nothing: they are where a net touches. One with a corner twice is a wire, with one corner three times a point.
  int net = 0;
  std::vector<double> mass;    // kg of cloth points, besides what their triangles weigh. None: 0
  std::vector<double> drag;    // 1/s of cloth points, instead of their fabric's
  std::vector<double> calm;    // N s/m, with which one that is tied follows the way its goal goes. None: 0
  // Solids. The last `skin` triangles of the sheet are their skins: they weigh nothing and hold nothing, their
  // fabric says how thick they are and how they rub. fill() puts the rest here.
  int skin = 0;
  std::vector<Stuff> stuffs;
  struct Place { double volume; std::array<double, 3> at; }; // m3, and where in the cube, 0 to 1
  struct Cell { std::array<int, 8> corner; int stuff; double size; std::array<Place, 8> place; }; // corners x fastest, in the scene's axes at rest
  std::vector<Cell> cells;
  struct Hang { std::array<int, 11> v; std::array<double, 11> w; double k; }; // N/m that keep the sum of w x at 0
  std::vector<Hang> hangs;
};

struct Options {
  double speed = 1e-3;      // m/s, a step is solved when corrections are below
  double linear = 1e-2;     // error of the linear solve, relative, in energy norm
  double pressure = 1e4;    // Pa, contact barrier
  // J/kg: N/m in the threads for every kg/m2 of cloth. A body that the scene moves pulls without limit, and friction would hold a rim
  // that hangs around it the firmer the more it pulls, until the cloth is several times its length. So from a half of this on, what
  // 250 m of the cloth weigh, it begins to slip, and at this it slips freely. Worn, draped or blown it is pulled by a hundredth of that.
  // Counted beyond the pull that it was drawn with (Shrink), and only as far as it is this friction that its threads pull against.
  double slips = 5e3;
  double flesh = 1e3;       // Pa, inside each other body parts give way at this
  double fine = 1;          // largest contact triangles at a crease between body parts, in cloth edges
  double settle = 1e-2;     // a pass over the stops that gains less than this share is the last
  double slip = 1e-3;       // m/s, friction is a spring below this
  double grip = .05;        // friction may differ from what the contacts give by this share
  int passes = 10;          // of friction at most, what is left is reported
  int rounds = 200;         // in a pass, then the step is taken again in two halves
  int halvings = 7;
  int order = 2;            // in time. 1 eats a swing: see cloth-new.md
  int card = 0;             // 0: the processor. Else a CUDA card, 1 is the first
  int steps = 0;            // on a card: that a step is cut into at least
  int log = 0; // print rounds from this one on
  std::function<void()> look; // called in every round, may throw to end a step
};

struct Report {
  bool solved = false;  // corrections below the tolerance
  bool arrived = false; // prescribed points reached their target
  int newton = 0, linear = 0, searches = 0, contacts = 0, pairs = 0, walls = 0;
  int solves = 0, again = 0; // of the linear system, those of a round after its first
  int patches = 0;       // of the preconditioner, solved
  int passes = 0;        // of friction forces
  int local = 0;         // rounds of a few places only
  double friction = 0;   // share by which it still differs from what the contacts give
  int parts = 0;         // steps actually taken
  int unfinished = 0;    // of them on a card, ended above the tolerance
  int cuts = 0;          // pairs of triangles that cut each other at the start
  int soft = 0;          // body points that may give way, another part is there
  double correction = 0; // m/s, last
  double gap = 0;        // m, smallest. Below 0: not measured
  double tSearch = 0, tNear = 0, tAssemble = 0, tLinear = 0;
  double tSetup = 0; // of tLinear, the preconditioner
};

class Solver {
public:
  Solver(const Scene &, Options = {});
  ~Solver();
  // Move prescribed points (pinned and body) to `target` in time h.
  Report step(double h, const std::vector<V3> &target);
  // Cloth points, then the body's as contact has them: those of the scene and
  // more where the surface is cut finer, with these triangles.
  const std::vector<V3> &position() const;
  std::vector<Tri> skin() const;
  std::vector<V3> &velocity();
  V3 &wind();
  V3 &gravity();
  std::vector<Load> &loads(); // one, or one a fabric
  double &air();
  std::vector<char> &settle();
  void anew(); // before the first step of a frame: friction forgets what it held by, see Self::handed
  // Whether triangle `a` of the cloth and `b` of it, or of the body if `side` is 1, may cut each other: the scene says so, or
  // they belong to skin of a solid that is drawn through itself just there.
  bool passes(int side, int a, int b) const;
  Options &options();         // card and steps may change between steps
  const char *beyond() const; // what a card can't do of this scene as it is now, null: nothing
  std::vector<V3> &field(); // m/s2 on top of gravity, for each cloth point. Empty: none
  // Everything the next step depends on, to go on from there. The Scene may have other
  // fabrics, held points and loads. Points, triangles and seams are the same. A body of another
  // number, or none, is met anew from where the Scene has it.
  void save(std::ostream &) const;
  // Go on from another solver of the same cloth and body, some of whose points are two or more here: `from` has the
  // number there of each cloth point, `thread` that of each seam, and `move` takes the new ones apart.
  void follow(Solver &, const std::vector<int> &from, const std::vector<int> &thread, const std::vector<V3> &move);
  // What the cloth carries now across the side of a triangle that is opposite to a corner, N/m. 0 if it's pressed together.
  std::vector<double> across(const std::vector<std::array<int, 2>> &side);
  std::vector<char> stillCut(); // cloth points of what goes through something and has done so since the start
  double grown(int stuff) const; // volume of a solid now over that at rest
  std::vector<double> threads() const; // the same for closed seams, 0 for those that are still drawn
  void load(std::istream &);

  struct Self;

private:
  std::unique_ptr<Self> self;
};
} // namespace cloth
