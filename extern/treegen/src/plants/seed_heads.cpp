#include "plants/seed_heads.hpp"

#include "plants/directions.hpp"

namespace treegen {

using std::cos, std::max, std::min, std::pow, std::sin, std::sqrt;

namespace {

const Colour cream("#fff8e8");

Sliver sliverOf(const Row& row, const std::string& name) { return {row.number(name + ".0"), row.number(name + ".1")}; }

class Painter {
 public:
  Painter(Surfaces& draw, const SeedHead& o, const HeadPlace& place, double variation, Random& random)
      : draw_(draw),
        o_(o),
        at_(place),
        variation_(variation),
        random_(random),
        metres_(1 / place.height),
        thin_(max(place.line, o.line * metres_)),
        around_(place.axis),
        seed_(place.colour.lerp(cream, o.pale) * ((1 - 0.5 * o.dark) * (place.line ? 1 : o.glow))),
        silk_(seed_.lerp(cream, 0.42)),
        awn_colour_(!o.awn_colour.empty() ? Colour(o.awn_colour) : o.dark ? seed_ * 0.55 : seed_.lerp(cream, 0.24)) {}
  void burr();
  void cylinder();
  void branches();

 private:
  struct Branch;
  double vary(double range = 1) { return 1 + (random_() - 0.5) * variation_ * range; }
  double fine(double width) const { return max(at_.line * 0.8, width * metres_); }
  V3 perpendicular(const V3& direction) { return Frame(direction)(PI * 2 * random_()); }
  // A point of the axis.
  V3 along(double t) const {
    return at_.base + at_.axis * (at_.length * t * (1 - 0.3 * o_.nod * t)) +
           at_.side * (at_.length * o_.nod * 0.72 * t * t) + up * (-at_.length * o_.nod * 0.62 * pow(t, 3));
  }
  void hair(const V3& from, const V3& direction, double length, double width, const Colour& colour) {
    draw_.strip({from, from + direction * length}, {fine(width), fine(width) * 0.2}, perpendicular(direction), colour);
  }
  void grains(const Branch& b);
  void spikelet(const V3& base, const V3& direction);
  void scales(const V3& base, const V3& direction, double length, double width, const Colour& colour);
  void awns(const V3& tip, const V3& direction);

  Surfaces& draw_;
  const SeedHead& o_;
  const HeadPlace& at_;
  const double variation_;
  Random& random_;
  const double metres_, thin_;  // one metre in heights of the plant, and the width of its threads
  const Frame around_;
  const Colour seed_, silk_, awn_colour_;
};

struct Painter::Branch {
  V3 node, way, across;
  double reach, sag, spin;
  V3 at(double u) const { return node + way * (reach * u) + up * (-reach * sag * 0.6 * u * u); }
};

void Painter::burr() {
  const V3 heart = at_.base + at_.axis * (at_.length * 0.4);
  draw_.tube(at_.base, heart, thin_, thin_, at_.stem, 4);
  draw_.bead(heart, at_.axis, at_.length * 0.1, at_.length * 0.1, seed_, 5, 3);
  for (int j = 0; j < o_.burr; j++) {
    const double z = 1 - 2 * (j + 0.5) / o_.burr;
    const V3 out = around_(j * turn) * sqrt(1 - z * z) + at_.axis * z;
    const double reach = at_.length * 0.62 * vary(1.2);
    const V3 flat = perpendicular(out);
    draw_.strip({heart, heart + out * (reach * 0.3), heart + out * reach}, {thin_ * 0.8, thin_, thin_ * 0.16}, flat,
                seed_ * vary());
  }
}

// A solid core of packed spikelets under a coat of bristles.
void Painter::cylinder() {
  const double wide = max(o_.cylinder * metres_, at_.line * 1.6);
  constexpr int steps = 7;
  const auto profile = [&](double t) {
    return wide * (o_.is_stout ? pow(sin(PI * (0.13 + 0.77 * t)), 0.6)
                               : std::min({1.0, 0.55 + 4 * t, 0.35 + 3.2 * (1 - t)}));
  };
  for (int j = 0; j < steps; j++) {
    const double t = double(j) / steps, next = double(j + 1) / steps;
    draw_.tube(along(t), along(next), profile(t) * 0.86, profile(next) * 0.86, seed_ * o_.core, 7);
  }
  const double size = o_.scale.value_or(1) * wide * 0.62 * sqrt(170.0 / o_.rows);
  for (int j = 0; j < o_.rows; j++) {
    const double t = (j + 0.5) / o_.rows;
    const V3 out = around_(j * turn), grain = along(t) + out * (profile(t) * 0.8);
    const V3 direction = (at_.axis + out * 0.75).normalized(), across = around_(j * turn + PI / 2);
    const V3 tip = grain + direction * (size * 1.5);
    const Colour colour = seed_ * vary(1.5);
    if (o_.scale) draw_.strip({grain, tip}, {size * 0.5, size * 0.06}, across, colour);
    else
      draw_.strip({grain, grain + direction * (size * 0.7), tip}, {size * 0.2, size * 0.42, size * 0.06}, across,
                  colour);
    for (int k = 0; k < o_.bristles; k++) {
      const V3 lean = (at_.axis + around_(j * turn + k - 0.5) * (0.9 + 0.3 * random_())).normalized();
      const double length = o_.bristle.length * metres_ * vary();
      hair(grain, lean, length, o_.bristle.width, silk_);
    }
  }
}

void Painter::branches() {
  if (o_.last > 0) {
    const int steps = o_.nod > 0.2 ? 6 : 3;
    for (int j = 0; j < steps; j++)
      draw_.tube(along(o_.last * j / steps), along(o_.last * (j + 1) / steps), thin_ * (1.5 - 0.8 * j / steps),
                 thin_ * (1.5 - 0.8 * (j + 1) / steps), at_.stem, 3);
  }
  const V3 aside = at_.side.cross(up);
  for (int i = 0; i < o_.nodes; i++) {
    const double t = o_.first + (o_.last - o_.first) * (o_.nodes > 1 ? i / (o_.nodes - 1.0) : 1);
    const V3 node = along(t);
    const V3 ahead = o_.nodes > 1 ? (along(min(1.0, t) + 0.02) - along(min(1.0, t) - 0.02)).normalized() : at_.axis;
    const double swell = o_.shape == "spindle" ? pow(sin(PI * (0.16 + 0.76 * t)), 0.8) * (1 - o_.taper * t)
                         : o_.shape == "even"  ? 1 - o_.taper * pow(t, 6)
                                               : 1 - o_.taper * t;
    for (int k = 0; k < o_.whorl; k++) {
      const double spin = o_.is_alternate ? i * PI : i * turn + k * 2 * PI / o_.whorl + (random_() - 0.5) * 0.7;
      V3 out = o_.is_alternate ? (aside * (i % 2 ? 1 : -1) + at_.side * 0.3).normalized() : around_(spin);
      if (o_.one_sided) out = out.lerp(at_.side, o_.one_sided).normalized();
      const double angle = (o_.open + (o_.close - o_.open) * t) * vary(0.7);
      const double reach = at_.length * o_.reach * swell * vary(0.9);
      const V3 way = (ahead * cos(angle) + out * sin(angle)).normalized();
      V3 across = way.cross(out);
      if (across.lengthSq() < 1e-6) across = perpendicular(way);
      const Branch b{node, way, across.normalized(), reach, o_.sag, spin};
      // Turned at random, so that the ribbon never shows its edge on one side only.
      const V3 flat = b.across.turned(way, PI * random_());
      const Colour& colour = o_.glow != 1 ? seed_ : at_.stem;  // silky heads have silky branches
      const auto width = [&](double share) { return thin_ * (1 - 0.55 * share); };
      if (std::abs(o_.sag) <= 0.1) draw_.strip({node, b.at(1)}, {width(0), width(1)}, flat, colour);
      else if (o_.bends == 2 || reach * at_.height < 0.12)
        draw_.strip({node, b.at(0.5), b.at(1)}, {width(0), width(0.5), width(1)}, flat, colour);
      else
        draw_.strip({node, b.at(0.33), b.at(0.67), b.at(1)}, {width(0), width(1 / 3.0), width(2 / 3.0), width(1)}, flat,
                    colour);
      grains(b);
    }
  }
}

void Painter::grains(const Branch& b) {
  const V3 under = -(up + b.way * -up.dot(b.way)).normalized();
  // On the finest heads a spikelet and its stalk share one tapering ribbon.
  const bool is_fine = o_.twig && !o_.is_solid && !o_.scales && !o_.awns && !o_.hairs && !o_.hang;
  for (int g = 0; g < o_.grains; g++) {
    const double u = o_.grains == 1 ? 1 : o_.from + (1 - o_.from) * (g + 1) / o_.grains;
    V3 place = b.at(u), direction;
    const V3 tangent = (b.way + up * (-b.sag * 1.2 * u)).normalized();
    const Frame around(tangent);
    if (o_.comb) direction = tangent * 0.55 + under * o_.comb + b.across * (0.16 * (g % 2 ? 1 : -1));
    else if (o_.ranks) direction = tangent + around(g * 2.09 + b.spin) * o_.ranks;
    else {
      const V3 out = around(g * turn + 6 * random_());
      direction = tangent + out * (o_.loose * (0.5 + random_()));
      if (is_fine) {
        direction = direction.normalized();
        const double stalk = b.reach * o_.twig * (1.25 - 0.8 * u) * vary();
        const double size = o_.spikelet.length * metres_ * vary(), wide = fine(o_.spikelet.width);
        const V3 across = perpendicular(direction);
        draw_.strip({place, place + direction * (stalk + size * 0.4), place + direction * (stalk + size)},
                    {thin_ * 0.5, wide, wide * 0.15}, across, seed_ * vary(1.4));
        continue;
      }
      if (o_.twig) {
        const V3 twig = (tangent + around(g * turn + 2 * random_()) * 0.8).normalized();
        const double stalk = b.reach * o_.twig * (1.25 - 0.8 * u) * vary();
        const V3 end = place + twig * stalk;
        draw_.strip({place, end}, {thin_ * 0.55, thin_ * 0.4}, perpendicular(twig), at_.stem);
        place = end;
      }
    }
    if (o_.hang) direction += up * -o_.hang;
    spikelet(place, direction.normalized());
  }
}

void Painter::spikelet(const V3& base, const V3& direction) {
  const double length = o_.spikelet.length * metres_ * (0.85 + 0.3 * random_()), width = fine(o_.spikelet.width);
  const Colour colour = seed_ * vary(1.4);
  const V3 tip = base + direction * length;
  if (o_.scales) scales(base, direction, length, width, colour);
  else if (o_.is_solid && o_.grains > 3) {
    // Rows of them overlap, so that only the pointed half of each one shows.
    draw_.tube(base + direction * (length * 0.1), tip, width, width * 0.14, colour, 3);
  } else if (o_.is_solid) {
    const V3 middle = base + direction * (length * 0.4);
    draw_.tube(base, middle, width * 0.3, width, colour * 0.86, 3);
    draw_.tube(middle, tip, width, width * 0.12, colour, 3);
  } else
    draw_.strip({base, base + direction * (length * 0.45), tip}, {width * 0.25, width, width * 0.12},
                perpendicular(direction), colour);
  const Frame ring(direction);
  for (int j = 0; j < o_.hairs; j++) {
    const V3 out = ring(j * turn + 6 * random_());
    const V3 lean = (direction + out * (0.35 + 0.3 * random_())).normalized();
    const double reach = o_.hair.length * metres_ * vary(1.2);
    hair(base + direction * (length * 0.12), lean, reach, o_.hair.width, silk_);
  }
  if (o_.awns) awns(tip, direction);
}

// Two rows of keeled scales, folded over the same flat middle.
void Painter::scales(const V3& base, const V3& direction, double length, double width, const Colour& colour) {
  const V3 plane = perpendicular(direction), face = plane.cross(direction);
  for (int j = 0; j < o_.scales; j++) {
    const double t = double(j) / o_.scales;
    const V3 root = base + direction * (length * t * 0.78);
    const double broad = o_.is_heart ? 1 - 0.55 * t : 0.62 + 0.8 * t * (1 - t) - 0.25 * t;
    for (const int side : {0, 1}) {
      const V3 reach = plane * ((side ? 1 : -1) * width * broad);
      const V3 middle = root + reach + direction * (length * 0.16);
      const V3 end = root + reach * (o_.is_heart ? 0.42 : 0.86) + direction * (length * (o_.is_heart ? 0.4 : 0.42));
      draw_.strip({root + face * (width * 0.12 * (1 - t)), middle, end},
                  {width * 0.2, width * 0.52 * broad, width * 0.08}, plane, colour * (0.78 + 0.34 * ((j + side) % 2)));
    }
  }
}

void Painter::awns(const V3& tip, const V3& direction) {
  const Frame ring(direction);
  const double start = 6 * random_(), width = fine(o_.awn.width);
  for (int j = 0; j < o_.awns; j++) {
    const V3 out = ring(start + j * 2 * PI / o_.awns);
    const V3 lean = (direction + out * (o_.flare * vary())).normalized();
    const double reach = o_.awn.length * metres_ * vary();
    const V3 elbow = tip + lean * (reach * (o_.knee ? 0.38 : 0.5));
    const V3 beyond = (lean + out * o_.knee + at_.side * o_.stream).normalized();
    const V3 end = elbow + beyond * (reach * (o_.knee ? 0.62 : 0.5)), across = perpendicular(lean);
    if (o_.knee || o_.stream) draw_.strip({tip, elbow, end}, {width, width * 0.8, width * 0.2}, across, awn_colour_);
    else draw_.strip({tip, end}, {width, width * 0.2}, across, awn_colour_);
  }
}

}  // namespace

SeedHead::SeedHead(const Row& row)
    : nodes(int(row.number("nodes"))),
      whorl(int(row.number("whorl", 1))),
      first(row.number("first")),
      last(row.number("last", 1)),
      reach(row.number("reach")),
      taper(row.number("taper", 0.5)),
      shape(row.text("shape")),
      open(row.number("open")),
      close(row.number("close", open)),
      sag(row.number("sag")),
      nod(row.number("nod")),
      one_sided(row.number("oneSided")),
      grains(int(row.number("grains"))),
      from(row.number("from", 0.3)),
      twig(row.number("twig")),
      ranks(row.number("ranks")),
      comb(row.number("comb")),
      hang(row.number("hang")),
      loose(row.number("loose", 0.2)),
      spikelet(sliverOf(row, "spikelet")),
      scales(int(row.number("scales"))),
      is_solid(row.number("solid") != 0),
      is_heart(row.number("heart") != 0),
      is_alternate(row.number("alternate") != 0),
      bends(int(row.number("bends"))),
      awns(int(row.number("awns"))),
      awn(sliverOf(row, "awn")),
      knee(row.number("knee")),
      flare(row.number("flare", 0.1)),
      stream(row.number("stream")),
      awn_colour(row.text("awnColour")),
      hairs(int(row.number("hairs"))),
      hair(sliverOf(row, "hair")),
      burr(int(row.number("burr"))),
      cylinder(row.number("cylinder")),
      rows(int(row.number("rows"))),
      bristles(int(row.number("bristles"))),
      bristle(sliverOf(row, "bristle")),
      core(row.number("core")),
      scale(row.maybe("scale")),
      is_stout(row.number("stout") != 0),
      line(row.number("line", 0.0005)),
      pale(row.number("pale")),
      dark(row.number("dark")),
      glow(row.number("glow", 1)),
      heads(row.number("heads", 1)),
      lean(row.number("lean", 1)),
      sweep(row.number("sweep")),
      low(row.number("tall.0", 0.77)),
      high(row.number("tall.1", 1)),
      length(row.maybe("length")),
      green(row.number("green")),
      leaves(int(row.number("leaves"))) {}

void drawSeedHead(Surfaces& draw, const SeedHead& o, const HeadPlace& place, double variation, Random& random) {
  Painter painter(draw, o, place, variation, random);
  if (o.burr) painter.burr();
  else if (o.cylinder) painter.cylinder();
  else painter.branches();
}

}  // namespace treegen
