// Three crowns of New Zealand that have a skeleton of their own in place of boughs: the young toothed lancewood, the
// kanuka and the mountain neinei. Ported from `coastCrowns` in plants/countries/new-zealand/coast-models.js.
#include <algorithm>

#include "../plants/surfaces.hpp"
#include "crowns.hpp"

namespace treegen {

namespace {

// A bare pole hung with long stiff leaves, like the ribs of a half-closed umbrella.
void growLancewood(Grower& grow, const Limb& trunk) {
  const Recipe& p = grow.p;
  Random& rand = grow.leaves.random;
  const int count = int(rounded(92 * p.density));
  for (int i = 0; i < count; i++) {
    const double u = (i + 0.4 * rand()) / count, t = p.start + (0.995 - p.start) * std::pow(u, 0.86);
    const double a = i * 2.39996 + 0.35 * rand();
    // Old leaves hang nearly closed. The youngest stand straight out or up.
    const double fresh = clamp((u - 0.84) / 0.16);
    const double fall = -1.16 + 0.42 * u + 1.7 * std::pow(fresh, 1.5) + 0.2 * (rand() - 0.5);
    const V3 dir = radial(a) * std::cos(fall) + up * std::sin(fall), side = radial(a + PI / 2);
    const double size = p.height * p.leaf_size * (0.86 + 0.3 * rand()) * (1 - 0.5 * std::pow(fresh, 1.4)) *
                        (0.82 + 0.18 * std::min(1.0, u * 4));
    const Node base = trunk.at(t);
    grow.leaves.blade(base, dir, side, size, base, 0.86 + 0.24 * rand());
    grow.leaves.bend(size, dir, side, 0.1 + 0.16 * rand(), 0.3);
  }
}

// Steep boughs from several stems, each with plumes at its end that stand apart from one another.
class Kanuka {
 public:
  explicit Kanuka(Grower& grow) : grow_(grow), p_(grow.p), h_(p_.height), bones_(p_.seed + 2073) {}
  void grow(const std::vector<Limb>& stems);

 private:
  void plume(const Limb& fork, const V3& root, double b, double light);

  Grower& grow_;
  const Recipe& p_;
  double h_;
  Random bones_;  // so that boughs keep their place when the density of the leaves changes
};

void Kanuka::grow(const std::vector<Limb>& stems) {
  const int boughs = int(rounded(1.45 * p_.branches)), forks = int(rounded(p_.forks));
  for (int i = 0; i < boughs; i++) {
    const double u = (i + 0.5) / boughs, a = i * 2.39996 + 0.5 * bones_();
    const Limb& stem = stems[size_t(i) % stems.size()];
    // They end on a tall dome that is widest just below its middle.
    const double top = h_ * (0.4 + 0.52 * u);
    const double wide = h_ * p_.spread * 1.12 * std::sqrt(std::max(0.02, 1 - square((u - 0.36) / 0.68))) * (0.5 + 0.5 * std::sqrt(bones_()));
    const Node from = stem.at(std::min(0.97, std::max(0.2, (top - wide * (0.7 + 0.5 * p_.lift) - 0.03 * h_) / stem.points.back().y)));
    V3 goal = radial(a) * wide;
    goal.y = top;
    const Limb bough = grow_.wood.limb(from, goal - from, p_.radius * (0.34 - 0.16 * u), 9, 8, 1, -0.1, 0.1);
    for (int f = 0; f <= forks; f++) {
      const double v = double(f) / forks;
      const Node root = bough.at(0.34 + 0.66 * v);
      const double b = a + (f == forks ? 0 : (f % 2 ? 1 : -1) * (0.55 + 0.6 * bones_()));
      const double reach = h_ * (0.05 + 0.034 * bones_()) * (1.1 - 0.3 * v);
      V3 step = radial(b) * (reach * (0.95 - 0.35 * v));
      step.y = reach * (0.7 + 0.5 * bones_());
      plume(grow_.wood.limb(root, step, p_.radius * 0.05, 4, 4, 2, -0.12, 0.2), root, b, 0.8 + 0.2 * v + 0.22 * u);
    }
  }
}

// Twigs gather towards the end of the fork.
void Kanuka::plume(const Limb& fork, const V3& root, double b, double light) {
  Random& rand = grow_.leaves.random;
  for (int m = 0; m < 4; m++) {
    const bool is_last = m == 3;
    const double c = b + (is_last ? 0 : m * 2.1 + bones_()), length = h_ * 0.026 * (0.8 + 0.5 * bones_());
    const Limb twig = grow_.wood.limb(fork.at(0.4 + 0.2 * m), radial(c) * (length * (is_last ? 0.35 : 0.8)) + up * length,
                                      p_.radius * 0.016, 2, 3, 3, -0.05, 0.3);
    const int count = p_.density ? int(rounded(6.4 * p_.density + rand())) : 0;
    for (int k = 0; k < count; k++) {
      const double g = c + k * 2.39996 + rand();
      const V3 dir = (radial(g) * (0.34 + 0.32 * rand()) + radial(b) * 0.24 + up * 0.95).normalized();
      V3 side = radial(g + PI / 2 + 0.9 * (rand() - 0.5));
      side = (side + dir * -side.dot(dir)).normalized();
      const double size = h_ * p_.leaf_size * (0.75 + 0.4 * rand());
      grow_.leaves.blade(twig.at(0.2 + 0.8 * k / count), dir, side, size, root, light);
    }
    if (m > 1) grow_.leaves.heads(twig, 1, 1, 1, twig[0]);
  }
}

// Bare arms like those of a candle holder, each with a single tuft at its end.
class Neinei {
 public:
  explicit Neinei(Grower& grow) : grow_(grow), p_(grow.p), h_(p_.height), rand_(grow.leaves.random) {}
  void grow(const Limb& trunk);

 private:
  struct Head {
    Limb line;
    double a;
  };
  void arm(const Node& from, double a, double reach, double top, double radius, int depth);
  void tuft(const Head& head);

  Grower& grow_;
  const Recipe& p_;
  double h_;
  Random& rand_;
  std::vector<Head> heads_;
};

void Neinei::arm(const Node& from, double a, double reach, double top, double radius, int depth) {
  V3 delta = radial(a) * reach;
  delta.y = std::max(0.05 * h_, top - from.y);
  // Bows down first, then up to its tuft.
  const Limb line = grow_.wood.limb(from, delta, radius, 10, 14, depth ? 2 : 1, -0.17, 0.74);
  if (depth == 2 || (depth == 1 && rand_() < 0.34)) return heads_.push_back({line, a});
  const Node tip = line.end();
  const double turn = 0.55 + 0.3 * rand_();
  for (const int sign : {-1, 1}) {
    const double length = h_ * (0.075 + 0.055 * rand_()) * (depth ? 0.8 : 1.15);
    arm(tip, a + sign * turn, length, tip.y + h_ * (0.085 + 0.075 * rand_()), radius * 0.72, depth + 1);
  }
}

void Neinei::tuft(const Head& head) {
  const int count = int(rounded(52 * p_.density));
  const V3 lean = radial(head.a) * 0.2, tip = head.line.points.back();
  const double vigour = 0.86 + 0.28 * rand_();
  for (int k = 0; k < count; k++) {
    const double age = (k + 0.5) / count, b = k * 2.39996 + head.a;
    const double polar = 0.14 + 1.75 * std::pow(age, 0.85) + 0.16 * (rand_() - 0.5);
    const V3 dir = (radial(b) * std::sin(polar) + up * std::cos(polar) + lean).normalized(), side = radial(b + PI / 2);
    const double size = h_ * p_.leaf_size * vigour * (0.62 + 0.5 * std::min(1.0, age * 2.6)) * (0.9 + 0.2 * rand_());
    grow_.leaves.blade(head.line.at(1 - 0.13 * age), dir, side, size, tip, 1.22 - 0.42 * age);
    grow_.leaves.bend(size, dir, side, 0.8 + 0.95 * age + 0.4 * rand_(), 0.55);
  }
}

void Neinei::grow(const Limb& trunk) {
  const int boughs = int(rounded(p_.branches));
  for (int i = 0; i < boughs; i++) {
    const double u = (i + 0.5) / boughs, a = i * 2.39996 + 0.5 * rand_();
    const double reach = h_ * p_.spread * (0.78 - 0.5 * u + 0.12 * rand_()), top = h_ * (0.5 + 0.17 * u + 0.05 * rand_());
    arm(trunk.at(p_.start + (0.99 - p_.start) * u), a, reach, top, p_.radius * (0.4 - 0.08 * u), 0);
  }
  for (size_t i = 0; i < heads_.size(); i++) {
    tuft(heads_[i]);
    const Limb& line = heads_[i].line;
    if (i % 5 == 1) grow_.leaves.heads(line, 1, 1, 1, line[0]);
  }
}

}  // namespace

void growBareCrown(Grower& grow, const Limb& trunk, const std::vector<Limb>& stems) {
  const std::string_view kind = grow.kind.crown->draw;
  if (kind == "ferox") growLancewood(grow, trunk);
  else if (kind == "kanuka") Kanuka(grow).grow(stems);
  else Neinei(grow).grow(trunk);
}

}  // namespace treegen
