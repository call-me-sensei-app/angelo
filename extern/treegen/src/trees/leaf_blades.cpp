#include "leaf_blades.hpp"

#include <array>

namespace treegen::leaf {

using std::abs, std::atan2, std::cos, std::exp, std::hypot, std::max, std::min, std::pow, std::sin;

Blades::Blades(const Design& design, int n) : design_(design), n_(n) {
  const LeafProfile& leaf = design.profile;
  for (int variant = 0; variant < 4; variant++) kinds_[variant] = kindOf(variant);
  switch (design.palm) {
    case Palm::broad: palm_ = {.shoulder = 0.105, .cut = 0.38, .bay = 1.23}; break;
    case Palm::sugar: palm_ = {.shoulder = 0.09, .lobule = 0.156, .cut = 0.39}; break;
    case Palm::silver: palm_ = {.shoulder = 0.043}; break;
    case Palm::fine: palm_ = {.shoulder = -0.051, .lobule = 0.037, .power = 1.13}; break;
    case Palm::star: palm_ = {.lobule = 0, .power = 1.49, .cut = 0.15}; break;
    case Palm::red: palm_ = {.cut = 0.45}; break;
    default: break;
  }
  switch (design.shape) {
    case Shape::seagrape: case Shape::paddle: case Shape::succulent: case Shape::fern: case Shape::pleated:
    case Shape::fan: case Shape::sword: case Shape::scale: has_own_shape_ = true; break;
    default: has_own_shape_ = false;
  }
  has_pointed_heart_ = design.blade == Blade::redbud || design.blade == Blade::lime || leaf.pointedHeart;
  const double half = (leaf.fingers.value_or(5) - 1) / 2;
  finger_width_ = 0.18 * leaf.fingerWidth.value_or(1) * pow(2 / half, 0.65);
  split_ = design.recipe.split_tip                          ? design.recipe.split_tip
           : design.form == Form::bilobed && !leaf.cleft ? 0.27
                                                         : 0;
}

// What somebody chose may fit several of these. They lie on top of each other, the first one highest.
Blades::Kind Blades::kindOf(int variant) const {
  const LeafProfile& leaf = design_.profile;
  const Shape shape = design_.shape;
  const bool has_lobes = leaf.lobes.value_or(0) != 0, has_fingers = leaf.fingers.value_or(0) != 0;
  const bool has_stalks = leaf.petiolule.value_or(0) != 0;
  if (leaf.scales || leaf.needled || shape == Shape::needle || shape == Shape::pine) return Kind::needles;
  if (shape == Shape::compound || shape == Shape::flame || shape == Shape::silk || leaf.pinnae.value_or(0) ||
      leaf.compound)
    return Kind::leaflets;
  if (shape == Shape::maple || shape == Shape::star || (has_lobes && shape == Shape::bloom)) return Kind::palm;
  if (shape == Shape::raceme && !has_stalks && design_.form == Form::none) return Kind::trefoil;
  if (design_.form == Form::cordate || shape == Shape::redbud) return Kind::heart;
  if (shape == Shape::sword || shape == Shape::scale) return Kind::own;
  if (shape == Shape::palmate ||
      (variant < 2 && (shape == Shape::floss || (has_fingers && (shape == Shape::bloom || has_stalks)))))
    return Kind::fingers;
  switch (shape) {
    case Shape::seagrape: case Shape::paddle: case Shape::succulent: case Shape::fern: case Shape::pleated:
    case Shape::fan: return Kind::own;
    default: return Kind::plain;
  }
}

Mark Blades::draw(const Spot& p) const {
  Mark mark;
  mark.width = design_.widthAt(p);
  // Also where something else is drawn over it, because it leaves its mark on the colour.
  if (has_own_shape_) drawOwn(p, mark);
  switch (kinds_[p.strand.variant]) {
    case Kind::plain: drawPlain(p, mark); break;
    case Kind::own: break;
    case Kind::fingers: drawFingers(p, mark); break;
    case Kind::heart: drawHeart(p, mark); break;
    case Kind::trefoil: drawTrefoil(p, mark); break;
    case Kind::palm: drawPalm(p, mark); break;
    case Kind::needles: drawNeedles(design_, p, mark); break;
    case Kind::leaflets: drawLeaflets(design_, p, mark); break;
  }
  finish(p, mark);
  return mark;
}

void Blades::drawOwn(const Spot& p, Mark& mark) const {
  switch (design_.shape) {
    case Shape::seagrape: return drawSeaGrape(p, mark);
    case Shape::paddle: return drawPaddle(p, mark);
    case Shape::succulent: return drawSucculent(p, mark);
    case Shape::fern: return drawFern(p, mark);
    case Shape::pleated: return drawPleats(p, mark);
    case Shape::fan: return drawFan(p, mark);
    default: return drawSword(p, mark);
  }
}

double Blades::network(const Spot& p) const {
  return abs(sin(p.strand.lateral(p.x) * 142 - 31 * p.x + p.speck * 0.76 + 1.7 * p.mottling));
}

// --- Simple blades ------------------------------------------------------------------

void Blades::drawPlain(const Spot& p, Mark& mark) const {
  const Strand& s = p.strand;
  const double f = s.f, x = p.x, ribs = design_.ribs;
  if (design_.shape == Shape::tulip) {
    // A shallow notch parts the two upper lobes. The lower pair reaches out to both sides of the stalk.
    const bool is_native = design_.blade == Blade::tulip_tree;
    const double top = is_native ? 0.837 + 0.15 * x + 0.011 * sin(9 * x + s.variant)
                                 : 0.79 + 0.19 * x + 0.017 * sin(5 * x + s.variant);
    const double waist = is_native ? 0.97 - 0.34 * exp(-square(f - 0.53) * 136) - 0.14 * f
                                   : 0.92 - 0.43 * exp(-square(f - 0.56) * 86) - 0.42 * f * f * f;
    mark.is_leaf = p.is_stem || (f > 0.02 + 0.32 * x * x && f < top && x < waist + p.serration * 0.3);
  } else if (design_.profile.wedge) {
    // Wedge-shaped pinnae end in a ragged, slanting edge.
    const double tip =
        0.855 + 0.097 * p.across + 0.028 * sin(29 * p.across + s.variant) + 0.024 * sin(53 * p.across + 2 * s.variant);
    mark.is_leaf = p.is_stem || (f > 0 && f < tip && x < 0.15 + 0.86 * f);
  } else {
    mark.is_leaf = p.is_stem || (f > 0 && f < 1 && x < mark.width);
    if (design_.blade == Blade::english_oak && !p.is_stem && f < 0.042 * exp(-x * 7)) mark.is_leaf = false;
    if (design_.form == Form::notched && f > 0.965 - 0.093 * exp(-x * 11)) mark.is_leaf = false;
  }
  if (design_.venation != Venation::native) return;  // `finish` draws them

  const double rib = p.midrib();
  if (design_.blade == Blade::yellowwood) {
    mark.vein = 1.37 * rib + 0.36 * exp(-abs(x - 0.12) * 36) + 0.16 * exp(-abs(sin(19 * x + 1.2 * f)) * 6);
  } else if (design_.form == Form::strap || design_.shape == Shape::frond) {
    mark.vein = rib + 0.43 * exp(-abs(sin(x * (1 + 0.5 * f) * ribs * PI)) * 7);
  } else {
    const double lateral = s.lateral(x) * ribs, fine = exp(-network(p) * 9);
    const double side = exp(-abs(lateral - rounded(lateral)) * (design_.profile.gumBlade ? 20 : 23));
    if (design_.profile.gumBlade) {
      const double margin = exp(-abs(x - 0.89 * mark.width) * 76);
      mark.vein = 0.83 * rib + 0.39 * side * (1 - 0.61 * x) + 0.18 * margin + 0.17 * fine;
    } else {
      mark.vein = rib + 0.73 * side * (1 - 0.78 * x) + 0.23 * fine;
    }
    // Two strong veins curve out from the foot of the midrib.
    if (design_.form == Form::hackberry)
      mark.vein = max(mark.vein, 0.93 * exp(-abs(f - (0.048 + 0.22 * x + 0.65 * x * x)) * 86));
  }
}

void Blades::drawSeaGrape(const Spot& p, Mark& mark) const {
  const double f = p.strand.f, up = (f - 0.209) * 1.68;
  const double a = atan2(p.across, up), radius = hypot(p.across, up);
  mark.is_leaf = p.is_stem || (f > 0 && f < 1 && radius < 0.737 + 0.524 * cos(a) - 0.054 * cos(3 * a));
  mark.vein = p.midrib() + 0.78 * exp(-abs(sin(a * 6)) * radius * 19);
  mark.tone = 0.69 * mark.vein;
}

// Leaves like those of bananas, torn between their veins.
void Blades::drawPaddle(const Spot& p, Mark& mark) const {
  const Strand& s = p.strand;
  const double f = s.f, x = p.x, v = s.v;
  const double cut = (f - 0.069 * x) * 27 + s.variant * 0.7 + 0.018 * sin(35 * x), line = rounded(cut);
  const bool is_named = design_.blade != Blade::none;
  const double edge = is_named ? 0.862 * pow(s.arch, 0.24) * (1.05 - 0.16 * f + s.side * 0.055)
                               : 0.94 * pow(s.arch, 0.38) * (0.83 + 0.27 * f);
  const double gap = cos(line * 14.9 + s.variant + s.side * 1.87);
  const auto [start, slope, narrow, spread, least] = is_named ? std::array{0.18, 0.46, 0.053, 0.28, 0.14}
                                                              : std::array{0.19, 0.52, 0.048, 0.34, 0.12};
  // The blade is metres long, so its edge fades over one texel. Hard ones would show as stairs along the stalk, the
  // margin and the tears. All these are texels from an edge, positive on the leaf.
  const double across = n_ * 0.24, up = n_ * 0.017;
  const double tear = gap > least ? min((x - start - slope * (1 - gap)) * across,
                                        ((narrow + spread * x * x) * gap - abs(cut - line)) * up)
                                  : -9;
  const double lamina = f > 0 ? min((edge - x) * across, max(-tear, (0.17 - x) * across)) : -9;
  mark.cover = clamp(0.45 + max(lamina, v < 0.83 ? (0.058 - x) * across : -9));
  mark.is_leaf = mark.cover > 0;
  mark.vein = 1.45 * p.midrib() + 0.47 * exp(-abs(sin(cut * PI)) * 8);
}

void Blades::drawSucculent(const Spot& p, Mark& mark) const {
  const double f = p.strand.f, v = p.strand.v, x = p.x;
  const double margin = design_.blade != Blade::none ? 0.88 * (1 - pow(f, 1.6)) * (0.96 + 0.31 * f) + p.serration * 0.72
                                                     : 0.83 * (1 - f * f) * (0.69 + 0.74 * f) + p.serration * 0.3;
  mark.is_leaf = v > 0 && v < 1 && x < margin;
  mark.vein = 0.4 * x + 0.48 * exp(-abs(margin - x) * 31);
}

void Blades::drawFern(const Spot& p, Mark& mark) const {
  const Strand& s = p.strand;
  const double f = s.f, x = p.x, v = s.v, pairs = design_.profile.pairs.value_or(14);
  if (design_.blade != Blade::none) {
    // Each pinna has a midrib of its own and rows of smaller pinnules.
    const bool is_silver = design_.blade == Blade::silver_fern;
    const double y = (f - x * (is_silver ? 0.104 : 0.16)) * pairs + s.side * 0.22 + 0.064 * sin(10 * x + s.variant);
    const double distance = abs(y - rounded(y));
    const auto& lobes = design_.profile.pinnule;
    const double round = lobes ? lobes->round : is_silver ? 0.5 : 0.41;
    const double length = pow(s.arch, round) * (1.2 - 0.73 * f), tip = x / max(0.001, length);
    const double groove = pow(0.5 + 0.5 * cos((x - distance * 0.074) * (is_silver ? 61 : 79) + s.side + y), 3);
    const double edge =
        lobes ? lobes->half * (1 - pow(tip, lobes->tip)) -
                    lobes->depth * square(0.5 + 0.5 * cos((x - distance * 0.09) * lobes->lobes + y))
              : (is_silver ? 0.413 : 0.46) * (1 - pow(tip, 3)) - (is_silver ? 0.13 : 0.22) * groove;
    mark.is_leaf = v > 0 && v < 1 && (x < 0.037 || (y > 0.43 && x < length && distance < edge));
    mark.vein = 0.91 * p.midrib() + 0.68 * exp(-distance * 16) + 0.18 * groove;
    return;
  }
  const double q = (f - 0.16 * x) * pairs + 0.15 * s.side + 0.09 * sin(14 * x + s.variant), d = abs(q - rounded(q));
  const double length = pow(s.arch, 0.57) * (1.25 - 0.67 * f);
  mark.is_leaf =
      p.is_stem ||
      (v > 0 && v < 1 && (x < 0.036 || (q > 0.32 && x < length && d < 0.405 - 0.16 * x + 0.058 * sin(56 * x + q))));
  mark.vein = 0.73 * p.midrib() + 0.43 * exp(-d * 24);
}

// Folds that spread from the stalk part into tapered fingers at the rim.
void Blades::drawPleats(const Spot& p, Mark& mark) const {
  const LeafProfile& leaf = design_.profile;
  const int variant = p.strand.variant;
  const double up = leaf.circular ? (p.strand.v - 0.436) * 1.77 : (p.strand.v - 0.16) * 1.3;
  const double a = atan2(p.across, up), radius = hypot(p.across, up), folds = leaf.fingers.value_or(21) + variant;
  const double phase = a * (leaf.circular ? folds * 0.62 : folds) + 0.08 * sin(27 * radius), split = abs(sin(phase));
  if (design_.blade != Blade::none) {
    // Split at the pleats, with a second short notch along the midrib of each finger.
    const double segment = rounded(phase / PI);
    const double tip = 0.924 + 0.029 * cos(4.7 * segment + variant) - 0.032 * abs(a);
    const double depth = leaf.split.value_or(0.42) * (1 + 0.097 * cos(7.1 * segment));
    const double edge = tip - depth * pow(split, 9) - 0.056 * pow(split, 2) - 0.067 * exp(-split * 11);
    mark.is_leaf = p.is_stem || (abs(a) < 1.47 && radius < edge);
  } else {
    const double rim =
        0.941 + 0.024 * sin(13 * a + variant) - leaf.split.value_or(0.3) * pow(split, 13) - 0.065 * split;
    mark.is_leaf = p.is_stem || (abs(a) < (leaf.circular ? 2.42 : 1.47) && radius < rim);
  }
  mark.vein = 0.57 * split + 0.34 * exp(-abs(sin(phase * 4)) * 7);
  mark.tone = 0.28 * split + 0.14 * radius;
}

// Veins spread from the stalk to a notched outer edge.
void Blades::drawFan(const Spot& p, Mark& mark) const {
  const int variant = p.strand.variant;
  const double x = p.x, side = p.strand.side, up = p.strand.f - 0.16;
  const double angle = atan2(x * 0.88, up), radius = hypot(x * 0.88, up);
  const bool is_ginkgo = design_.blade == Blade::ginkgo;
  const double notch = is_ginkgo ? (0.114 + 0.09 * variant) * exp(-x * 12) + 0.014 * sin(angle * 13 + side * variant)
                                 : (0.11 + 0.042 * variant) * exp(-x * 12);
  const double rim = 0.805 + 0.013 * sin(angle * 39 + variant) - notch + p.serration * 0.32;
  mark.is_leaf = p.is_stem || (angle < (is_ginkgo ? 1.36 - 0.054 * variant : 1.19) + 0.06 * side && radius < rim);
  if (is_ginkgo) {
    // Each vein forks towards the edge. Both branches curve away gradually and alike.
    const double split = clamp((radius - 0.16) * 3.6);
    mark.vein = 0.75 * exp(-abs(abs(sin(angle * 17)) - 0.69 * split) * 9) +
                0.41 * exp(-abs(abs(cos(angle * 34)) - 0.7 * clamp((radius - 0.45) * 3.7)) * 9) * split;
  } else {
    mark.vein = 0.56 * exp(-abs(sin(angle * 29)) * 7) + 0.32 * exp(-abs(sin(angle * 58)) * 6);
  }
  mark.tone = 0.19 * radius;
}

// Swords and scales.
void Blades::drawSword(const Spot& p, Mark& mark) const {
  const double f = p.strand.f, v = p.strand.v, x = p.x;
  double width;
  switch (design_.blade) {
    case Blade::monkey_puzzle: width = 0.92 * pow(1 - f, 0.81) * (1 + 0.39 * f); break;
    case Blade::dragon_tree: width = 0.831 * pow(1 - pow(f, 2.6), 0.64); break;
    case Blade::joshua_tree: width = 0.899 * pow(1 - f, 0.71) * (0.98 + 0.66 * f); break;
    case Blade::cabbage_tree: width = 0.87 * pow(1 - pow(f, 2.2), 0.51) * (0.67 + 0.37 * p.strand.arch); break;
    default:
      if (design_.shape == Shape::sword) {
        width = 0.82 * pow(1 - f, design_.form == Form::strap ? 0.34 : 0.63);
      } else {
        width = 0.91 * (1 - f) * (1 + f * 0.54);
        if (!design_.profile.scales) width *= 0.67 + 0.038 * design_.ribs + 0.18 * p.strand.arch;
      }
  }
  if (design_.teeth) width += p.serration * 0.54;
  mark.width = width;
  mark.is_leaf = v > 0 && v < 1 && x < width;
  mark.vein = 0.54 * p.midrib() + 0.27 * exp(-abs(sin(x * 39 + 0.9 * f)) * 5);
  mark.tone = 0.18 * f;
}

// --- Parts that spread from one point -------------------------------------------------

// Leaflets like the fingers of a hand.
void Blades::drawFingers(const Spot& p, Mark& mark) const {
  const LeafProfile& leaf = design_.profile;
  const double up = (p.strand.f - 0.19) * 1.54, angle = atan2(p.across, up), radius = hypot(p.across, up);
  const double half = (leaf.fingers.value_or(5) - 1) / 2, interval = 1.26 / half;
  const double finger = max(0.0, min(2 * half, rounded(angle / interval + half))) - half;
  const double delta = angle - finger * interval;
  const double along = radius * cos(delta) / (1.18 - 0.288 * abs(finger) / half), off = radius * abs(sin(delta));
  double width = finger_width_ * pow(sin(PI * clamp(along)), 0.89) * (0.86 + along * 0.22);
  const double tooth = leaf.tooth.value_or(0);
  if (leaf.serrated) width *= 1 + edgeOffset(Margin::serrate, 15 * along + 0.24 * finger, tooth);
  if (leaf.obovate) {
    const double phase = 14 * along + 0.16 * p.strand.side + 0.19 * finger;
    width *= (0.42 + 1.26 * along) * (1 + edgeOffset(Margin::twice_serrate, phase, tooth));
  }
  // Each leaflet has a narrow stalk, with air between neighbours right down to where they meet.
  if (const double stalk = leaf.petiolule.value_or(0))
    width = min(width, 0.012 + 0.39 * interval * radius * clamp((along - stalk) * 8));
  mark.is_leaf = p.is_stem || (along > 0 && along < 1 && off < width);
  mark.vein = exp(-off * 94) + 0.36 * exp(-abs(sin(26 * along - off * 15)) * 8);
}

void Blades::drawHeart(const Spot& p, Mark& mark) const {
  const double f = p.strand.f, x = p.x, teeth = design_.teeth;
  const double up = (f - 0.24) * (has_pointed_heart_ ? 1.46 : 1.27);
  const double a = atan2(p.across, up), radius = hypot(p.across, up);
  double margin = 0;
  if (design_.form == Form::cordate) {
    if (design_.blade != Blade::none && design_.margin != Margin::native)
      margin = edgeOffset(design_.margin, a * teeth / PI, design_.recipe.tooth_depth);
    else margin = 0.024 * sin(a * teeth * 2);
  }
  double rim;
  if (design_.profile.threeLobed) {
    const double lobe = 0.195 * exp(-abs(abs(a) - 1.1) * 4.3);
    rim = 0.69 + 0.13 * cos(a) + 0.25 * exp(-x * 7) + lobe + margin;
  } else if (has_pointed_heart_) {
    rim = 0.68 + 0.32 * cos(a) - 0.121 * cos(3 * a) + 0.214 * exp(-x * 5) + margin * (1 - exp(-x * 8));
  } else {
    rim = 0.68 + 0.38 * cos(a) - 0.19 * cos(3 * a) + 0.077 * exp(-x * 16) + margin;
  }
  // The shoulders of a balsa leaf end in two shallow corners.
  if (design_.profile.angled) rim += 0.085 * exp(-abs(abs(a) - 0.95) * 7);
  mark.is_leaf = p.is_stem || (f > 0.035 + 0.203 * exp(-x * 6) && f < 1 && radius < rim);
  mark.vein = p.midrib() + 0.68 * exp(-abs(sin(5 * a)) * radius * 30) + 0.2 * exp(-network(p) * 9);
}

// Three leaflets, like those of laburnum.
void Blades::drawTrefoil(const Spot& p, Mark& mark) const {
  const double up = (p.strand.f - 0.21) * 1.64, a = atan2(p.across, up), radius = hypot(p.across, up);
  const double finger = max(-1.0, min(1.0, rounded(a / 1.17))), d = a - finger * 1.17;
  const double along = radius * cos(d) / (1.24 - 0.27 * abs(finger)), off = radius * abs(sin(d));
  const double width = (design_.blade == Blade::golden_chain ? 0.244 : 0.31) * pow(sin(PI * clamp(along)), 0.71);
  mark.is_leaf = p.is_stem || (off < width && along > 0 && along < 1);
  mark.vein = exp(-off * 82) + 0.49 * exp(-abs(sin(21 * along - 9 * off)) * 8);
}

// Maples, planes and sweetgums.
void Blades::drawPalm(const Spot& p, Mark& mark) const {
  const LeafProfile& leaf = design_.profile;
  const Palm palm = design_.palm;
  const Strand& s = p.strand;
  const double up = palm == Palm::red || palm == Palm::sugar ? (s.f - 0.309) * 1.47 : (s.f - 0.386) * 1.63;
  const double angle = atan2(p.across, up), radius = hypot(p.across, up), count = leaf.lobes.value_or(5);
  const double spread = leaf.spread.value_or(palm == Palm::trident ? 3.52 : palm == Palm::red ? 0.64 : 0);
  // Goes round once from one lobe to the next. The sector is 0 on the rib of a lobe and 1 in the bay beside it.
  const double a = angle * count + 0.081 * sin(3 * angle + s.variant) + spread * sin(angle);
  const double sector = abs(a / (2 * PI) - rounded(a / (2 * PI))) * 2;
  const double tooth =
      design_.margin == Margin::native
          ? leaf.tooth.value_or(0.023) * (sin(45 * angle + s.variant) + 0.48 * sin(91 * angle + s.side))
          : edgeOffset(design_.margin, angle * (design_.teeth ? design_.teeth : 12) / PI, design_.recipe.tooth_depth);
  mark.is_leaf = p.is_stem || (s.f > 0 && s.f < 1 && radius < palmEdge(p, angle, a, sector) + tooth);
  if (palm != Palm::none) {
    // Smaller veins fork outwards from the closest rib.
    const double off = radius * sin(sector * PI / count);
    const double fork = (radius - 0.85 * off) * 7 + 0.18 * s.side + 0.021 * p.speck;
    mark.vein = 1.18 * exp(-off * 86) + 0.55 * exp(-abs(fork - rounded(fork)) * 24) * clamp(radius * 3);
  } else {
    const double line = abs(sin(a * 0.5)) * radius;
    mark.vein = 0.89 * exp(-line * 32) + 0.46 * exp(-abs(sin(radius * 26 - 6 * line)) * 11);
  }
  mark.vein += 0.17 * exp(-network(p) * 8);
}

// Shorter lobes at the foot and broader outer shoulders tell planes and maples from a star with equal rays.
double Blades::palmEdge(const Spot& p, double angle, double a, double sector) const {
  const Palm palm = design_.palm;
  const int variant = p.strand.variant;
  const double depth = design_.profile.depth.value_or(0.52), wave = 1 - sector;
  if (palm == Palm::trident) {
    // The outer points lean towards the middle one, above a foot like a wedge.
    const double upper = 0.56 + 0.42 * pow(wave, 1.4) + 0.025 * sin(6 * angle + variant);
    return mix(upper, 0.604 + 0.21 * cos(angle), clamp((abs(angle) - 1.03) * 3.2));
  }
  if (palm == Palm::hawthorn)
    return (0.67 + 0.29 * cos(angle)) * (1 - depth + depth * pow(0.5 + 0.5 * cos(a), 0.82));
  const bool is_star = design_.shape == Shape::star;
  if (palm == Palm::none || palm == Palm::rounded) {
    const double heel =
        is_star ? 0.87 + 0.08 * cos(angle) : 0.81 + 0.148 * cos(angle) - 0.16 * pow(max(0.0, -cos(angle)), 4);
    if (palm == Palm::rounded)
      return heel * (1 - depth + depth * pow(0.5 + 0.5 * cos(a), 0.63)) * (1 + 0.057 * sin(3 * a + variant));
    const double lobule = is_star ? 0 : (0.119 * cos(3 * a) + 0.035 * cos(6 * a)) * wave * (1 - wave) * 3.65;
    return (1 - depth + depth * pow(wave, is_star ? 1.65 : 1.19) + lobule) * heel;
  }
  const double web = sin(wave * PI), foot = clamp((-cos(angle) - 0.1) * 1.32);
  const double lobe =
      pow(wave, palm_.power) + web * (palm_.shoulder + palm_.lobule * cos(3.8 * a + p.strand.side * 0.28));
  const double reach = (0.972 - 0.09 * abs(sin(angle))) * (1 - foot * palm_.cut), bay = depth * palm_.bay;
  return (reach * (1 - bay + bay * lobe) + 0.023 * sin(3 * a + variant) * web) *
         (0.994 + 0.033 * sin(3 * angle + variant) + 0.028 * sin(8 * angle));
}

// --- Changes of any blade -------------------------------------------------------------

void Blades::finish(const Spot& p, Mark& mark) const {
  const Recipe& recipe = design_.recipe;
  const double f = p.strand.f, x = p.x;
  if (design_.form == Form::cordate && recipe.apex > 0) {
    const double narrow = 1 - 0.7 * recipe.apex, lower = clamp(f / narrow);
    const double width = f < narrow ? 0.92 * pow(sin(PI * lower), 0.49) * (1.36 - 0.86 * lower) + 0.078 * f
                                    : 0.078 * (1 - f) / (1 - narrow);
    mark.is_leaf = p.is_stem || (f > 0.023 + 0.117 * exp(-x * 6) && x < width);
  }
  if (recipe.basal_notch && !p.is_stem && f < recipe.basal_notch * exp(-x * 5)) mark.is_leaf = false;
  if (design_.form == Form::bilobed && design_.profile.cleft) {
    // One blade with two round lobes, and ribs that spread from the stalk.
    const double lobe = (x - 0.43) / 0.53, round = std::sqrt(max(0.0, 1 - lobe * lobe));
    const double top = min(0.51 + 0.48 * round, 1 - *design_.profile.cleft * exp(-x * 6));
    mark.is_leaf = (p.is_stem && f < 0.3) || (f > 0.51 - 0.5 * round && f < top);
    mark.vein = exp(-abs(sin(10 * atan2(x, (f - 0.16) * 1.8))) * 14);
  }
  if (split_ && f > 1 - split_ * exp(-x * 5)) mark.is_leaf = false;
  if (design_.venation != Venation::native) {
    mark.vein = design_.veinPattern(p, mark.width);
  } else if (design_.profile.basalRibs) {
    // Strong ribs run from the foot to the tip on both sides, as in the family of Melastoma.
    const double arch = pow(p.strand.arch, 0.78);
    const double inner = exp(-abs(x - 0.39 * arch) * 69), outer = exp(-abs(x - 0.73 * arch) * 54);
    mark.vein = (0.36 * mark.vein + p.midrib() + inner + 0.81 * outer) * recipe.vein_width;
  } else if (recipe.vein_width != 1) {
    mark.vein = pow(max(0.0, mark.vein), 1 / recipe.vein_width);
  }
}

}  // namespace treegen::leaf
