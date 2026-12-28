#include "plants/wild_plan.hpp"

#include <charconv>

namespace treegen {

using std::cos, std::max, std::min, std::pow, std::sin, std::sqrt;

namespace {

const Colour straw("#b4924f"), faded_petal("#d8b98a"), faded_stem("#a98a50"), pale_green("#a9bd6c");

// Reads one part of a plan, such as "leaves.0.leaf.".
class Reader {
 public:
  Reader(const Row& row, std::string_view species, std::string path)
      : row_(row), species_(species), path_(std::move(path)) {}

  Reader operator[](std::string_view part) const { return {row_, species_, path_ + std::string(part) + "."}; }
  explicit operator bool() const {
    return std::ranges::any_of(row_.cells(), [&](const Row::Cell& cell) { return cell.name.starts_with(path_); });
  }
  double number(std::string_view name, double otherwise = 0) const {
    return row_.number(path_ + std::string(name), otherwise);
  }
  int whole(std::string_view name, int otherwise = 0) const { return int(number(name, otherwise)); }
  std::optional<double> maybe(std::string_view name) const { return row_.maybe(path_ + std::string(name)); }
  std::string_view text(std::string_view name, std::string_view otherwise = {}) const {
    const std::string_view word = row_.text(path_ + std::string(name));
    return word.empty() ? otherwise : word;
  }
  bool has(std::string_view name) const { return row_.has(path_ + std::string(name)); }
  std::vector<Turned> turned(std::string_view name) const {
    const std::vector<double> numbers = row_.numbers(path_ + std::string(name));
    std::vector<Turned> rows;
    for (size_t i = 0; i < numbers.size(); i += 2) rows.push_back({numbers[i], numbers[i + 1]});
    return rows;
  }
  Shade shade(std::string_view name = "shade") const {
    return has(name) ? wildShade(species_, path_ + std::string(name)) : Shade();
  }

  // Lengths of a strip are those of the usual style unless the plan has others.
  StripStyle strip(const StripStyle& usual) const {
    return {.panel = whole("panel", usual.panel),
            .shape = text("shape", usual.shape),
            .rows = whole("rows", usual.rows),
            .cols = whole("cols", usual.cols),
            .fold = number("fold", usual.fold),
            .ripple = number("ripple"),
            .notch = number("notch"),
            .fringe = number("fringe"),
            .teeth = number("teeth"),
            .lobes = whole("lobes"),
            .depth = number("depth", usual.depth),
            .sweep = number("sweep", usual.sweep),
            .thick = number("thick"),
            .edge = has("edge") ? std::optional(Colour(text("edge"))) : std::nullopt,
            .shade = shade()};
  }

  BladePlan blade(BladePlan plan = {}) const {
    plan.length = number("len");
    plan.width = number("w", plan.width);
    plan.pitch = number("pitch", plan.pitch);
    plan.stir = number("stir", plan.stir);
    plan.droop = number("droop", plan.droop);
    plan.roll = number("roll", plan.roll);
    plan.stalk = number("stalk");
    plan.colour = text("colour");
    plan.strip = strip({});
    const std::string_view points = text("outline");
    for (const char *at = points.data(), *end = at + points.size(); at < end;) {
      double values[3] = {};
      for (double& value : values) {
        at = std::from_chars(at, end, value).ptr;
        if (at == end || *at++ == ' ') break;
      }
      plan.outline.push_back({values[0], values[1], values[2]});
    }
    plan.plate = {.panel = whole("panel"),
                  .rings = whole("rings", 3),
                  .cup = number("cup", 0.12),
                  .nerve = number("nerve"),
                  .width = number("width", 1),
                  .teeth = number("teeth"),
                  .wave = number("wave"),
                  .is_palmate = has("palmate"),
                  .shade = plan.strip.shade};
    return plan;
  }

  LeafPlan leaf() const {
    LeafPlan plan{.blade = blade(),
                  .petiole = number("petiole"),
                  .uneven = number("uneven"),
                  .stand = number("stand", 0.9),
                  .scatter = number("scatter", 0.5),
                  .arch = number("arch", 0.35),
                  .girth = maybe("girth"),
                  .stalk_colour = text("stalkColour"),
                  .fan = whole("fan"),
                  .pairs = whole("pairs", 3),
                  .rank = whole("rank", 1),
                  .inner = whole("inner", 3),
                  .pitch = number("pitch", 0.6),
                  .droop = number("droop", 0.7),
                  .roll = number("roll", 0.4),
                  .start = number("start", 0.35),
                  .angle = number("angle", 1.1),
                  .branch = number("branch", 0.45),
                  .is_ternate = has("ternate"),
                  .is_even = has("even")};
    if (const Reader part = (*this)["leaflet"])
      plan.leaflet = part.blade(plan.fan         ? BladePlan{.pitch = 0.3, .droop = 0.5}
                                : plan.rank > 1 ? BladePlan{.pitch = 0, .stir = 0.4, .droop = 0.4}
                                                : BladePlan{.pitch = 0, .droop = 0.4, .roll = 0.3});
    return plan;
  }

  RingPlan ring(const StripStyle& usual = {.panel = 1, .shape = "obovate", .rows = 6, .cols = 4, .fold = 0.1}) const {
    RingPlan plan{.count = whole("n"),
                  .width = number("w"),
                  .length = number("len", 1),
                  .shift = number("shift"),
                  .from = number("from", 0.05),
                  .ragged = number("ragged", 0.1),
                  .stir = number("stir", 0.12),
                  .first = number("e0", 0.35),
                  .last = number("e1", 0.1),
                  .roll = number("roll"),
                  .colour = text("colour"),
                  .strip = strip(usual)};
    plan.strip.edge.reset();
    return plan;
  }

  std::optional<BodyPlan> body(std::string_view name) const {
    const Reader part = (*this)[name];
    if (!part) return std::nullopt;
    return BodyPlan{part.number("0"), part.number("1"), part.text("2")};
  }

  FlowerPlan flower() const {
    FlowerPlan plan{.radius = number("r"),
                    .draw = has("draw") ? wildFlowerDraw(species_) : nullptr,
                    .tube = turned("tube"),
                    .tube_style = {.sides = whole("sides", 8), .shade = shade("tubeShade")},
                    .button = body("button"),
                    .disc = body("disc"),
                    .pistil = body("pistil"),
                    .disc_florets = whole("disc.3", 26)};
    if (const Reader part = (*this)["calyx"]) {
      auto& calyx = plan.calyx.emplace(part.text("colour"), part.turned("rows"),
                                       LatheStyle{part.whole("sides", 7), part.whole("panel"), part.shade()},
                                       part.ring({.shape = "tepal", .rows = 3, .cols = 2, .fold = 0.1}));
      // JavaScript takes the rows of the cup for those of its sepals as well and then draws none. Their random
      // numbers still count.
      if (!calyx.rows.empty()) calyx.ring.strip.rows = -1;
    }
    for (int i = 0; i < whole("petals.length"); i++)
      plan.petals.push_back((*this)["petals." + std::to_string(i)].ring());
    if (const Reader part = (*this)["stamens"])
      plan.stamens = {part.whole("n"),        part.number("len"),        part.number("spread", 0.35),
                      part.number("fat", 0.035), part.number("thin", 0.012), part.number("long", 1.5),
                      part.has("ring"),       part.text("colour", "#e9e7b0"), part.text("anther", "#f1c232")};
    if (const auto bud = body("bud")) plan.bud = *bud;
    if (const auto fruit = body("fruit")) plan.fruit = *fruit;
    return plan;
  }

  HeadPlan head() const {
    const std::string_view type = text("type");
    const bool is_panicle = type == "panicle", is_raceme = type == "raceme";
    HeadPlan plan{.type = type,
                  .draw = has("draw") ? wildHeadDraw(species_) : nullptr,
                  .count = whole("n"),
                  .arms = whole("arms"),
                  .rays = type == "double" ? whole("rays") : 0,
                  .whorl = whole("whorl", 1),
                  .length = number("len"),
                  .reach = number("reach"),
                  .cluster = number("cluster"),
                  .low = number("low", 0.1),
                  .pack = number("pack", 0.7),
                  .loose = number("loose", 0.25),
                  .sag = number("sag"),
                  .raise = number("up"),
                  .hub = number("hub"),
                  .nod = number("nod"),
                  .lean = number("lean", 0.45),
                  .crook = number("crook", 0.03),
                  .from = number("from", is_panicle ? 0.7 : 0.6),
                  .one_sided = number("oneSided"),
                  .buds = number("buds", 0.2),
                  .taper = number("taper", is_raceme ? 0.35 : 0.6),
                  .shrink = number("shrink", 0.5),
                  .depth = number("depth", 0.08),
                  .dome = number("dome", 0.25),
                  .bulge = number("bulge"),
                  .open = number("open", 0.95),
                  .flat = number("flat", 0.7),
                  .radiate = number("radiate"),
                  .radiate_width = number("radiateWidth", 0.42),
                  .stagger = number("stagger", 0.04),
                  .stir = number("stir"),
                  .fall = number("fall"),
                  .bare = number("bare", 0.35),
                  .closed = number("closed", type == "corymb" ? 0.06 : type == "cyme" ? 0.25 : 0.12),
                  .girth = maybe("girth"),
                  .tilt = maybe("tilt"),
                  .rise = maybe("rise"),
                  .bud_rise = maybe("budRise"),
                  .face = maybe("face"),
                  .lift = maybe("lift"),
                  .is_even = has("even"),
                  .has_rays = number("rays", 1) != 0,
                  .colour = text("colour"),
                  .stalk = text("stalk")};
    if (const Reader part = (*this)["bracts"]) {
      plan.bracts = type == "double" ? part.ring({.shape = "linear", .rows = 3, .cols = 1, .fold = 0.1})
                                     : part.ring({.shape = "lance", .rows = 4, .cols = 2, .fold = 0.1});
      plan.bract_radius = part.number("r");
    }
    if (const Reader part = (*this)["bract"]) plan.bract = part.blade();
    return plan;
  }

 private:
  const Row& row_;
  std::string_view species_;
  std::string path_;
};

// What is left of a colour that was written down as a word such as #4e752d.
Colour asWritten(const Colour& colour) {
  const Colour s = colour.toSrgb();
  const auto byte = [](double c) { return rounded(clamp(c * 255, 0, 255)) / 255; };
  return Colour(byte(s.r), byte(s.g), byte(s.b)).toLinear();
}

V3 raised(const V3& a, const V3& b, double height) { return a.lerp(b, 0.5) + up * height; }

}  // namespace

WildPlant::WildPlant(const Recipe& p, const Row& cover, const Row& plan, Sink& sink, Random& random, bool is_picture)
    // Stems as thin as a hair stay whole on the picture of a card.
    : organs(sink, p, p.height / cover.number("height"), is_picture ? 1.05 * cover.number("height") / p.resolution : 0),
      random(random),
      in_bud(p.variant == "buds" || p.variant == "young"),
      in_seed(p.variant == "dry" || p.variant == "ripe"),
      p_(p),
      plan_(plan),
      height_(cover.number("height")),
      fade_(in_seed ? 0.8 : p.variant == "faded" ? 0.45 : 0),
      width_(p.spread * height_),
      girth_(plan.number("girth", 0.002)) {
  green = Colour(p.leaf).lerp(straw, fade_);
  petal = Colour(p.tips).lerp(faded_petal, fade_);
  stem = plan.has("stemColour") ? Colour(plan.text("stemColour")) : green.lerp(pale_green, 0.25);
  stem = twig_ = stem.lerp(faded_stem, fade_);
  const Reader reader(plan, p.species, "");
  flower_ = reader["flower"].flower();
  if (const Reader part = reader["head"]) head_ = part.head();
  if (const Reader part = reader["armHead"]) arm_head_ = part.head();
  for (int i = 0; i < reader.whole("leaves.length"); i++) {
    const Reader part = reader["leaves." + std::to_string(i)];
    leaves_.push_back({part["leaf"].leaf(), part.whole("n"), part.whole("whorl", 1), part.maybe("at"),
                       part.number("from"), part.number("to"), part.number("jitter"), part.number("taper", 0.45),
                       part.number("ranked"), part.number("twist")});
  }
}

void WildPlant::blade(const V3& base, const V3& direction, const BladePlan& plan, double size, const V3& normal) {
  const Colour colour = (plan.colour.empty() ? green : Colour(plan.colour).lerp(straw, fade_)) * vary(0.42);
  const double pitch = plan.pitch + (random() - 0.5) * plan.stir;
  const double droop = plan.droop * vary(0.5);
  const double roll = (random() - 0.5) * plan.roll;
  const auto placed = [&](auto style) {
    style.axis = normal;
    style.pitch = pitch;
    style.droop = droop;
    style.roll = roll;
    return style;
  };
  if (plan.outline.empty())
    organs.strip(base, direction, plan.length * size, plan.width * size, colour, placed(plan.strip));
  else organs.plate(base, direction, plan.length * size, plan.outline, colour, placed(plan.plate));
}

// Flat leaflets hang from an arching stalk.
void WildPlant::compound(const V3& base, double a, const LeafPlan& plan, double size) {
  const BladePlan& leaflet = *plan.leaflet;
  const double length = plan.blade.length * size;
  const double pitch = plan.pitch + (random() - 0.5) * 0.3;
  const double droop = plan.droop * vary(0.4);
  const LeafPlane at(base, ray(a), up, length, pitch, droop, (random() - 0.5) * plan.roll);
  const double girth = plan.girth.value_or(0.0016) * sqrt(size);
  const Colour rachis = plan.stalk_colour.empty() ? green.lerp(pale_green, 0.25) : Colour(plan.stalk_colour);
  organs.curve({at(0, 0), at(0, length * 0.35), at(0, length * 0.7), at(0, length)}, girth, girth * 0.5, rachis,
               {.sides = 4, .steps = 5});
  const auto pinna = [&](double y, int side, double grow) {
    const V3 root = at(0, y);
    const V3 ahead = (at(0, y + length * 0.02) - root).normalized();
    const V3 across = (at(length * 0.02, y) - root).normalized();
    const double angle = side * plan.angle;
    const V3 way = (ahead * cos(angle) + across * sin(angle)).normalized();
    const V3 normal = across.cross(ahead).normalized();
    if (plan.rank > 1) {
      const V3 tip = root + way * (length * plan.branch * grow);
      organs.curve({root, tip}, girth * 0.6, girth * 0.3, rachis, {.sides = 3});
      const V3 lateral = way.cross(normal).normalized();
      for (int j = 1; j <= plan.inner; j++)
        for (int s = -1; s <= 1; s += 2) {
          const bool is_last = j == plan.inner;
          const V3 out = is_last ? way.normalized() : (way * cos(double(s)) + lateral * sin(double(s))).normalized();
          blade(root.lerp(tip, double(j) / plan.inner), out, leaflet, size * grow * (is_last ? 1 : 0.8), normal);
          if (is_last) break;
        }
      return;
    }
    V3 stalk = root;
    if (leaflet.stalk) {
      stalk = root + way * (leaflet.stalk * size);
      organs.curve({root, stalk}, girth * 0.6, girth * 0.4, rachis, {.sides = 3});
    }
    blade(stalk, way, leaflet, size * grow, normal);
  };
  if (plan.is_ternate) {
    for (const int side : {-1, 1}) pinna(length * 0.995, side, 1);
  } else {
    for (int j = 0; j < plan.pairs; j++) {
      const double t = double(j) / plan.pairs;
      for (const int side : {-1, 1})
        pinna(length * (plan.start + (0.96 - plan.start) * t), side,
              plan.is_even ? 1 : 0.62 + 0.55 * sin(PI * (0.18 + 0.72 * t)));
    }
  }
  pinna(length, 0, plan.is_ternate ? 1.08 : 1);
}

void WildPlant::leaf(const V3& base, double a, const LeafPlan& plan, double size) {
  size *= vary(0.34);
  V3 root = base;
  if (plan.petiole) {
    const double length = plan.petiole * size * (plan.uneven ? vary(plan.uneven) : 1);
    const double rise = plan.stand + (random() - 0.5) * plan.scatter;
    const LeafPlane at(base, ray(a), up, length, rise + plan.arch, 2 * plan.arch);
    const double girth = plan.girth.value_or(0.0018);
    root = organs.curve({base, at(0, length * 0.5), at(0, length)}, girth, girth * 0.7,
                        plan.stalk_colour.empty() ? stem : Colour(plan.stalk_colour), {.sides = 4, .steps = 4});
  }
  if (plan.fan) {
    for (int k = 0; k < plan.fan; k++) {
      const double turned = k * 2 * PI / plan.fan;
      blade(root, ray(a + turned), *plan.leaflet, size * (0.82 + 0.18 * cos(turned)));
    }
  } else if (plan.leaflet) compound(root, a, plan, size);
  else blade(root, ray(a), plan.blade, size);
}

void WildPlant::petals(const V3& base, const V3& axis, double spin, double r, const RingPlan& ring,
                       const Colour& usual, bool is_open) {
  const Frame around(axis);
  const Colour colour = ring.colour.empty() ? usual : Colour(ring.colour).lerp(faded_petal, fade_);
  StripStyle style = ring.strip;
  style.axis = axis;
  style.droop = is_open ? ring.first - ring.last : -0.25;
  style.roll = ring.roll;
  for (int i = 0; i < ring.count; i++) {
    const V3 out = around(spin + (i + ring.shift) * 2 * PI / ring.count);
    const double length = r * ring.length * vary(ring.ragged);
    const Colour shade = colour * vary(0.22);
    style.pitch = is_open ? ring.first + (random() - 0.5) * ring.stir : 1.5;
    organs.strip(base + out * (r * ring.from), out, length, r * ring.width * (is_open ? 1 : 0.7), shade, style);
  }
}

V3 WildPlant::flower(const V3& foot, const V3& axis, double spin, double size, bool is_open) {
  const FlowerPlan& f = flower_;
  const double r = f.radius * size;
  const Frame around(axis);
  V3 base = foot;
  const auto lathe = [&](const std::vector<Turned>& rows, const Colour& colour, const LatheStyle& style) {
    std::vector<Turned> scaled = rows;
    for (Turned& row : scaled) row = {row.y * r, row.radius * r};
    return organs.lathe(base, axis, scaled, colour, style);
  };
  if (f.draw && is_open && !in_seed) f.draw(*this, {base, axis, around, spin, r});
  if (f.calyx) {
    const auto& calyx = *f.calyx;
    const Colour colour = calyx.colour.empty() ? stem : Colour(calyx.colour);
    if (!calyx.rows.empty()) base = lathe(calyx.rows, colour, calyx.lathe);
    if (calyx.ring.count)
      petals(base, axis, spin + PI / calyx.ring.count, r, calyx.ring, asWritten(colour).lerp(faded_petal, fade_),
             is_open || in_seed);
  }
  if (in_seed) {
    if (!f.calyx || f.calyx->rows.empty())
      organs.ball(base + axis * (r * 0.12), axis, r * f.fruit.width, r * f.fruit.height,
                  f.fruit.colour.empty() ? stem : Colour(f.fruit.colour), 7, 4);
    return base;
  }
  if (!is_open) {
    const auto [w, h, word] = f.bud;
    const Colour colour = !word.empty() ? Colour(word) : in_bud ? stem : petal.lerp(stem, 0.4);
    lathe(
        {{0, w * 0.5}, {h, w}, {1.3 * h, w * 0.8}, {2 * h, 0.02}}, colour,
        {.sides = 7, .shade = [&](Colour& c, double t, double, double) { c = c.lerp(stem, max(0.0, 0.7 - 1.6 * t)); }});
    return base;
  }
  if (!f.tube.empty()) base = lathe(f.tube, petal, f.tube_style);
  for (const RingPlan& ring : f.petals) petals(base, axis, spin, r, ring, petal, is_open);
  centre(base, axis, around, r);
  return base;
}

// What the petals stand around.
void WildPlant::centre(const V3& base, const V3& axis, const Frame& around, double r) {
  const FlowerPlan& f = flower_;
  if (f.button)
    organs.ball(base + axis * (r * f.button->height * 0.5), axis, r * f.button->width, r * f.button->height,
                Colour(f.button->colour), 5, 2);
  if (f.disc) {
    const auto [w, h, word] = *f.disc;
    const Colour colour(word);
    organs.lathe(base + axis * (r * 0.02), axis,
                 {{0, w * r}, {h * 0.55 * r, w * 0.93 * r}, {h * 0.9 * r, w * 0.62 * r}, {h * r, w * 0.02 * r}}, colour,
                 {12, 3, [](Colour& c, double t, double, double) { c *= 0.72 + 0.4 * t; }});
    const int n = f.disc_florets;
    for (int k = 0; k < n; k++) {
      const double t = sqrt((k + 0.5) / n) * 0.95;
      const V3 place = base + around(k * turn) * (r * w * t) + axis * (r * (0.02 + h * sqrt(1 - t * t * 0.8)));
      organs.ball(place, axis, r * w * 0.95 / sqrt(n), r * w * 0.13, colour * (0.85 + 0.45 * random()), 4, 2);
    }
  }
  if (f.stamens) {
    const auto& s = *f.stamens;
    const Colour colour(s.colour), anther(s.anther);
    for (int k = 0; k < s.count; k++) {
      const double t = s.is_ring ? 1 : sqrt((k + 0.6) / s.count);
      const V3 out = around(k * turn);
      const V3 tip = base + axis * (r * s.length * (1 - 0.25 * t) * vary(0.2)) + out * (r * s.spread * t);
      organs.curve({base + out * (r * 0.05 * t), tip}, r * s.thin, r * s.thin * 0.7, colour, {.sides = 3});
      organs.ball(tip, axis, r * s.fat, r * s.fat * s.stretch, anther, 4, 2);
    }
  }
  if (f.pistil)
    organs.ball(base + axis * (r * f.pistil->height * 0.5), axis, r * f.pistil->width, r * f.pistil->height * 0.6,
                Colour(f.pistil->colour), 7, 4);
}

// The stalk of a single flower. Flowers that nod hang from a crook.
void WildPlant::pedicel(const V3& node, double a, double length, double rise, double size, bool is_open,
                        const HeadPlan& h) {
  const double girth = h.girth.value_or(0.0011) * sqrt(size);
  const V3 out = ray(a);
  V3 tip, axis;
  if (h.nod) {
    const V3 crown = node + out * (length * 0.42) + up * (length * (0.8 + 0.2 * rise));
    tip = crown + out * (length * 0.42) + up * (-length * 0.3 * h.nod);
    organs.curve({node, node + out * (length * 0.14) + up * (length * 0.52), crown, tip}, girth, girth * 0.7, twig_,
                 {.sides = 4, .steps = 8});
    axis = (out * h.face.value_or(0.35) + up * -h.nod).normalized();
  } else {
    tip = node + out * (length * cos(rise)) + up * (length * sin(rise));
    if (length > 1e-5)
      organs.curve({node, raised(node, tip, -0.09 * length), tip}, girth, girth * 0.75, twig_,
                   length < 0.009 ? StalkStyle{.sides = 3, .steps = 1} : StalkStyle{.sides = 4, .steps = 3});
    const double tilt = h.tilt.value_or(rise);
    axis = (out * cos(tilt) + up * sin(tilt)).normalized();
  }
  flower(tip, axis, a, size, is_open);
}

void WildPlant::umbel(const V3& node, const V3& axis, double a, const HeadPlan& h, double size) {
  const Frame around(axis);
  const int n = int(rounded(h.count * (h.is_even ? 1 : vary(0.25))));
  if (h.hub) organs.ball(node, axis, h.hub * size, h.hub * size, twig_, 6, 3);
  if (h.bracts)
    petals(node, axis, a, h.bract_radius * size, *h.bracts, asWritten(green).lerp(faded_petal, fade_), true);
  const double girth = h.girth.value_or(0.0009);
  for (int k = 0; k < n; k++) {
    const double t = (k + 0.5) / n;
    const double tilt = h.low + (1 - h.low) * pow(1 - t, h.pack), e = tilt * PI * 0.5;
    const V3 out = (around(a + k * turn) * cos(e) + axis * sin(e)).normalized();
    const double length = h.reach * size * vary(h.loose);
    V3 tip = node + out * length;
    if (h.sag) tip.y -= h.sag * length * (1 - tilt);
    const V3 face = h.sag     ? (out + up * -h.sag).normalized()
                    : h.raise ? (out + axis * h.raise).normalized()
                              : out;
    if (h.has_rays)
      organs.curve({node, raised(node, tip, (h.sag ? 0.18 : -0.04) * length), tip}, girth, girth * 0.7, twig_,
                   {.sides = 3, .steps = h.sag ? 4 : 2});
    const double grow = size * vary(0.2);
    flower(tip, face, a + k, grow, !in_bud && random() > h.closed);
  }
}

void WildPlant::stalked(const V3& node, double a, double length, const HeadPlan& h, double size) {
  const V3 out = ray(a), tip = node + out * (length * 0.8) + up * (length * 0.62);
  organs.curve({node, node + out * (length * 0.36) + up * (length * 0.46), tip}, 0.0019, 0.0015, twig_,
               {.sides = 4, .steps = 4});
  umbel(tip, (out * 0.75 + up * h.tilt.value_or(0.65)).normalized(), a, h, size);
}

void WildPlant::head(const HeadPlace& place, const HeadPlan& h) {
  twig_ = h.stalk.empty() ? stem : Colour(h.stalk).lerp(faded_stem, fade_);
  if (h.draw) h.draw(*this, place);
  else if (h.type == "single") single(place, h);
  else if (h.type == "umbel") umbel(place.point(1), place.axis, place.angle, h, place.size);
  else if (h.type == "raceme") raceme(place, h);
  else if (h.type == "corymb") corymb(place, h);
  else if (h.type == "double") doubleUmbel(place, h);
  else if (h.type == "cyme") cyme(place, h);
  else if (h.type == "panicle") panicle(place, h);
}

void WildPlant::single(const HeadPlace& place, const HeadPlan& h) {
  const V3 out = ray(place.angle);
  V3 top = place.point(1), axis;
  if (h.nod) {
    const double length = h.crook;
    const V3 crown = top + out * (length * 0.5) + up * (length * 0.7);
    const V3 end = top + out * (length * 1.15) + up * (length * (0.7 - 0.7 * h.nod));
    organs.curve({top, crown, end}, girth_ * 0.7, girth_ * 0.55, h.colour.empty() ? twig_ : Colour(h.colour),
                 {.steps = 7});
    top = end;
    axis = (out * h.face.value_or(0.3) + up * -h.nod).normalized();
  } else axis = (place.axis + out * (h.lean * vary(1.1))).normalized();
  const double spin = random() * 6.28;
  flower(top, axis, spin, place.size, !in_bud);
}

void WildPlant::raceme(const HeadPlace& place, const HeadPlan& h) {
  const auto& [point, axis, a, size] = place;
  const int n = int(max(2.0, rounded(h.count * (0.5 + 0.5 * size) * vary(0.15)))), w = h.whorl;
  for (int k = 0; k < n; k++) {
    const double t = w > 1 ? (k / w) / std::ceil(double(n) / w) : double(k) / n;
    const V3 node = point(h.from + (1 - h.from) * (h.is_even ? t : pow(t, 0.88)));
    const double angle = h.one_sided ? a + (k % 2 ? 1 : -1) * h.one_sided * random()
                         : w > 1     ? a + (k % w) * 2 * PI / w + (k / w) * 0.7 + 0.25 * random()
                                     : a + k * turn;
    const bool is_bud = t > 1 - h.buds || in_bud;
    const double grow = size * (1 - h.taper * t) * (is_bud ? 0.8 - 0.4 * max(0.0, t - 0.7) : 1);
    if (h.bract) blade(node, ray(angle), *h.bract, size * (1 - 0.6 * t));
    const double length = h.length * size * (1 - h.shrink * t) * vary(0.3), rise = h.rise.value_or(0.3);
    pedicel(node, angle, length, is_bud ? h.bud_rise.value_or(rise) : rise, grow, !is_bud, h);
  }
}

// Stalks of different lengths that all reach the same flat or gently domed top.
void WildPlant::corymb(const HeadPlace& place, const HeadPlan& h) {
  const auto& [point, axis, a, size] = place;
  const V3 top = point(1);
  const double girth = h.girth.value_or(0.0012);
  for (int k = 0; k < h.arms; k++) {
    const double t = sqrt((k + 0.4) / h.arms), angle = a + k * turn;
    const V3 node = point(1 - h.depth * t), out = ray(angle);
    const double reach = h.reach * size * t * vary(0.25);
    const double rise = h.reach * size * (h.lift.value_or(0.5) - h.dome * t * t) * vary(0.12);
    const V3 hub = top + out * reach + up * rise;
    organs.curve({node, node + out * (node.distanceTo(hub) * 0.42 * t) + up * ((hub.y - node.y) * 0.4), hub}, girth,
                 girth * 0.7, twig_, {.sides = 4, .steps = 3});
    for (int j = 0; j < h.count; j++) {
      const double q = sqrt((j + 0.3) / h.count), b = angle + j * turn;
      const double height = h.cluster * size * (0.75 - (h.bulge ? h.bulge * q * q : 0.22 * q)) * vary(0.2);
      const V3 tip = hub + ray(b) * (h.cluster * size * q) + up * height;
      organs.curve({hub, tip}, girth * 0.55, girth * 0.4, twig_, {.sides = 3});
      const V3 face = (ray(b) * (h.tilt.value_or(0.3) * vary(1)) + up).normalized();
      const double grow = size * vary(0.2);
      flower(tip, face, b, grow, !in_bud && random() > h.closed);
    }
  }
}

// Rays rise from one point, and each of them carries a flat small umbel.
void WildPlant::doubleUmbel(const HeadPlace& place, const HeadPlan& h) {
  const auto& [point, axis, a, size] = place;
  const V3 node = point(1);
  const Frame around(axis);
  const int n = int(max(3.0, rounded(h.rays * (0.45 + 0.55 * size))));
  const double girth = h.girth.value_or(0.0009);
  if (h.bracts) petals(node, axis, a, h.bract_radius, *h.bracts, asWritten(green).lerp(faded_petal, fade_), true);
  for (int k = 0; k < n; k++) {
    const double t = sqrt((k + 0.35) / n), tilt = t * h.open * (in_bud ? 0.5 : 1);
    const V3 side = around(a + k * turn), way = side * sin(tilt) + axis * cos(tilt);
    const V3 tip = node + way * (h.reach * size * (1 + h.flat * (1 / cos(tilt) - 1)) * vary(0.1));
    organs.curve({node, node.lerp(tip, 0.5) + axis * (-0.05 * h.reach * size), tip}, girth, girth * 0.6, twig_,
                 {.sides = 3, .steps = 2});
    const V3 face = (axis + side * (0.35 * t)).normalized();
    const Frame ring(face);
    const bool is_rim = t > 0.68 && h.radiate;
    for (int j = 0; j < h.count; j++) {
      const double q = sqrt((j + 0.2) / h.count);
      const V3 out = ring(j * turn + k);
      const V3 at = tip + out * (h.cluster * size * q) + face * (h.cluster * size * (0.55 - 0.25 * q * q));
      if (j % 2 == 0) organs.curve({tip, at}, girth * 0.45, girth * 0.35, twig_, {.sides = 3});
      flower(at, (face + out * (0.35 * q)).normalized(), j, size * vary(0.2), !in_bud);
      // The large, deeply cleft petals at the edge face outwards.
      if (is_rim && !in_bud && !in_seed && q > 0.55 && out.dot(side) > 0.25)
        organs.strip(at, out, h.radiate * size * vary(0.2), h.radiate * size * h.radiate_width, petal,
                     {.axis = face,
                      .panel = 1,
                      .shape = "heart",
                      .pitch = 0.2,
                      .droop = 0.25,
                      .rows = 5,
                      .cols = 4,
                      .notch = 0.45});
    }
  }
}

void WildPlant::cyme(const HeadPlace& place, const HeadPlan& h) {
  const auto& [point, axis, a, size] = place;
  const V3 hub = point(1);
  const int n = int(max(1.0, rounded(h.count * vary(0.3))));
  for (int k = 0; k < n; k++) {
    const double angle = a + k * 2 * PI / n + random() * 0.6;
    const V3 node = k ? point(1 - h.stagger * k) : hub;
    const double length = h.length * size * vary(0.5) * (k ? 1 : 0.7), grow = size * vary(0.15);
    pedicel(node, angle, length, h.rise.value_or(0.8) + (k ? 0 : 0.4), grow, !in_bud && (k < 2 || random() > h.closed),
            h);
  }
}

void WildPlant::panicle(const HeadPlace& place, const HeadPlan& h) {
  const auto& [point, axis, a, size] = place;
  const int n = h.arms;
  const double girth = h.girth.value_or(0.0012);
  for (int k = 0; k < n; k++) {
    const double t = double(k) / n;
    const V3 node = point(h.from + (1 - h.from) * (h.stir ? clamp(t + h.stir * (random() - 0.5) / n) : t));
    const double angle = a + k * turn;
    const double length = h.reach * size * (1 - h.taper * t) * vary(0.3);
    const double e = h.rise.value_or(0.7) * (h.stir ? vary(h.stir) : 1);
    // `fall` bends an arm over, and its flowers follow the arch.
    const auto bough = [&](double q) {
      return node + ray(angle) * (length * cos(e) * q) + up * (length * (sin(e) * q - h.fall * q * q * (1 - 0.8 * t)));
    };
    const V3 tip = bough(1);
    std::vector<V3> arm;
    if (h.fall) arm = {node, bough(0.33), bough(0.67), tip};
    else arm = {node, raised(node, tip, (h.sag ? 0.12 : -0.06) * length), tip};
    organs.curve(arm, girth, girth * 0.6, twig_, {.sides = 4, .steps = 4});
    const int m = int(max(1.0, rounded(h.count * (1 - 0.4 * t))));
    for (int j = 0; j < m; j++) {
      const bool is_last = j == m - 1;
      const double u = m == 1 ? 1 : h.bare + (1 - h.bare) * (double(j + 1) / m);
      const double stalk = h.length * size * (is_last ? 0.3 : 1) * vary(0.4), grow = size * vary(0.15);
      pedicel(h.fall ? bough(u) : node.lerp(tip, u), angle + (is_last ? 0 : j * 2.4), stalk, h.lift.value_or(0.8), grow,
              !in_bud && random() > h.closed, h);
    }
  }
}

void WildPlant::basalLeaves(double phase, double root, double density) {
  const Reader set(plan_, p_.species, "basal.");
  if (!set) return;
  const LeafPlan plan = set["leaf"].leaf();
  const int crowns = set.whole("crowns", 1), n = int(max(1.0, rounded(set.number("n") * min(1.6, density))));
  const double ring = set.number("ring", 0.004), lift = set.number("lift", 0.001 * height_);
  for (int i = 0; i < n; i++) {
    const double a = phase + i * turn + 0.25 * random();
    const int c = i % crowns;
    const V3 crown = ray(phase + c * turn) * (crowns > 1 ? root * 1.6 * sqrt(double(c) / crowns) : 0);
    // Outer leaves lie lower than the young ones at the heart of the crown.
    const double age = 1 - double(i) / n;
    LeafPlan own = plan;
    if (plan.petiole) own.stand -= set.number("fan", 0.35) * (age - 0.5);
    else own.pitch = own.blade.pitch -= set.number("fan", 0.5) * (age - 0.5);
    V3 foot = crown + ray(a) * (ring * age);
    foot.y = lift;
    leaf(foot, a, own, 0.72 + 0.34 * age);
  }
}

void WildPlant::drawStem(double phase, int i, int count, double root, double splay) {
  const double a = phase + i * turn + 0.3 * random(), q = sqrt((i + 0.3) / count);
  const V3 out = ray(a), side = ray(a + PI / 2), start = out * (root * q);
  const double height =
      height_ * plan_.number("stature", 0.9) * (i ? 1 - plan_.number("uneven", 0.32) * random() : 1);
  const double bow = (random() - 0.5) * plan_.number("bow", 0.08) * height;
  const double reach = splay * q * vary(0.3);
  const double curl = plan_.number("curl", 1.3), creep = plan_.number("creep"), arch = plan_.number("arch");
  const double drift = p_.variant == "windswept" ? 0.2 : 0;
  const std::function<V3(double)> line = [&](double t) {
    V3 point = start + out * (reach * pow(t, curl)) + side * (bow * sin(PI * t));
    const double low = !creep    ? t
                       : t < creep ? 0.04 * t
                                   : 0.04 * creep + (1 - 0.04 * creep) * pow((t - creep) / (1 - creep), 1.5);
    point.y = height * (arch ? t * (1 + arch - arch * t) : low);
    point.x += p_.lean * point.y + drift * height_ * t * t;
    return point;
  };
  const int steps = int(plan_.number("steps", 8));
  std::vector<V3> points;
  for (int j = 0; j <= steps; j++) points.push_back(line(double(j) / steps));
  organs.curve(std::move(points), girth_, girth_ * plan_.number("fine", 0.5), stem,
               {.sides = int(plan_.number("sides", 6)), .steps = steps});

  for (int k = 0; k < int(leaves_.size()); k++) {
    const StemLeaves& l = leaves_[size_t(k)];
    for (int j = 0; j < l.count; j++) {
      const double t =
          l.at ? *l.at
               : l.from + (l.to - l.from) * (j / max(1.0, l.count - 1.0)) * (l.jitter ? 1 - l.jitter * random() : 1);
      const double size = 1 - l.taper * (l.at ? 0 : (t - l.from) / max(0.01, 1 - l.from));
      for (int m = 0; m < l.whorl; m++) {
        const double around = l.ranked ? (j % 2 ? 1 : -1) * l.ranked : k + j * (l.whorl == 2 ? PI / 2 : turn);
        leaf(line(t), a + around + l.twist * j + m * 2 * PI / l.whorl + 0.2 * random(), l.leaf, size);
      }
    }
  }
  if (!head_) return;
  const int arms = int(plan_.number("branches.n"));
  const double from = plan_.number("branches.from"), to = plan_.number("branches.to"),
               e = plan_.number("branches.rise", 0.95);
  const bool is_paired = plan_.has("branches.pair");
  for (int j = 0; j < arms; j++) {
    const V3 node = line(from + (to - from) * (j / max(1.0, arms - 1.0)));
    const double angle = a + j * (is_paired ? PI : turn) + (is_paired ? j / 2 * PI / 2 : 0) + 0.3 * random();
    const double length =
        plan_.number("branches.len") * (1 - plan_.number("branches.taper", 0.4) * j / arms) * vary(0.35);
    const V3 way = ray(angle), tip = node + way * (length * cos(e)) + up * (length * sin(e));
    const V3 mid = node + way * (length * cos(e) * 0.62) + up * (length * sin(e) * 0.42);
    organs.curve({node, mid, tip}, girth_ * 0.62, girth_ * 0.4, stem, {.sides = 5, .steps = 5});
    const std::function<V3(double)> arm = [&](double u) {
      return u < 0.5 ? node.lerp(mid, u * 2) : mid.lerp(tip, u * 2 - 1);
    };
    const int leafy = int(plan_.number("branches.leaves"));
    for (int k = 0; k < leafy; k++) leaf(arm(0.2 + 0.6 * k / leafy), angle + 1.6 + k * PI, leaves_.back().leaf, 0.5);
    if (leafy) leaf(node, angle, leaves_.back().leaf, 0.62);
    head({arm, (way * (cos(e) * 0.6) + up * sin(e)).normalized(), angle, plan_.number("branches.size", 0.85)},
         arm_head_ ? *arm_head_ : *head_);
  }
  head({line, (line(1) - line(0.98)).normalized(), a, 1}, *head_);
}

void WildPlant::draw() {
  const double density = p_.density * (p_.variant == "sparse" ? 0.5 : p_.variant == "peak" ? 1.5 : 1);
  if (!density) return;
  const int count = int(max(1.0, rounded(plan_.number("stems", 5) * density)));
  const double phase = random() * 2 * PI;
  const double root = plan_.number("root", 0.12) * width_, splay = plan_.number("splay", 0.5) * width_;
  basalLeaves(phase, root, density);
  for (int i = 0; i < count; i++) drawStem(phase, i, count, root, splay);
}

void drawWildPlan(const Recipe& recipe, const Row& cover, Sink& sink, Random& random, bool is_picture) {
  WildPlant(recipe, cover, tables::wild_plans(recipe.species), sink, random, is_picture).draw();
}

}  // namespace treegen
