#include "leaf_design.hpp"

namespace treegen::leaf {

using std::abs, std::cos, std::exp, std::floor, std::max, std::min, std::pow, std::sin;

namespace {

constexpr Word<Shape> shapes[] = {
    {"oak", Shape::oak},           {"maple", Shape::maple},         {"star", Shape::star},
    {"round", Shape::round},       {"lance", Shape::lance},         {"frond", Shape::frond},
    {"wattle", Shape::wattle},     {"compound", Shape::compound},   {"needle", Shape::needle},
    {"pine", Shape::pine},         {"scale", Shape::scale},         {"palmate", Shape::palmate},
    {"pleated", Shape::pleated},   {"fern", Shape::fern},           {"fan", Shape::fan},
    {"bloom", Shape::bloom},       {"sword", Shape::sword},         {"flame", Shape::flame},
    {"redbud", Shape::redbud},     {"floss", Shape::floss},         {"raceme", Shape::raceme},
    {"brush", Shape::brush},       {"silk", Shape::silk},           {"tulip", Shape::tulip},
    {"succulent", Shape::succulent}, {"paddle", Shape::paddle},     {"seagrape", Shape::seagrape},
    {"apple", Shape::apple},
};

constexpr Word<Form> forms[] = {
    {"", Form::none},
    {"hackberry", Form::hackberry},
    {"elm", Form::elm},
    {"chestnut", Form::chestnut},
    {"triangle", Form::triangle},
    {"diamond", Form::diamond},
    {"pointed", Form::pointed},
    {"ovate", Form::ovate},
    {"obovate", Form::obovate},
    {"mucronate", Form::mucronate},
    {"oblong", Form::oblong},
    {"lance", Form::lance},
    {"strap", Form::strap},
    {"cordate", Form::cordate},
    {"notched", Form::notched},
    {"rhombic", Form::rhombic},
    {"fiddle", Form::fiddle},
    {"spoon", Form::spoon},
    {"bilobed", Form::bilobed},
    {"mitten", Form::mitten},
    {"lobed", Form::lobed},
    {"mixed", Form::mixed},
    {"redBeech", Form::red_beech},
    {"hardBeech", Form::hard_beech},
    {"mountainBeech", Form::mountain_beech},
    {"blackBeech", Form::black_beech},
    {"celery", Form::celery},
    {"toatoa", Form::toatoa},
    {"rewarewa", Form::rewarewa},
};

constexpr Word<Margin> margins[] = {
    {"native", Margin::native},       {"serrate", Margin::serrate}, {"double", Margin::twice_serrate},
    {"scalloped", Margin::scalloped}, {"spiny", Margin::spiny},     {"wavy", Margin::wavy},
};

constexpr Word<Venation> venations[] = {
    {"native", Venation::native},     {"pinnate", Venation::pinnate}, {"palmate", Venation::palmate},
    {"parallel", Venation::parallel}, {"arcuate", Venation::arcuate}, {"marginal", Venation::marginal},
    {"forked", Venation::forked},
};

constexpr Word<Blade> blades[] = {
    {"", Blade::none},
    {"English Oak", Blade::english_oak},
    {"Eastern Cottonwood", Blade::cottonwood},
    {"Sweet Orange", Blade::orange},
    {"Big Sagebrush", Blade::sagebrush},
    {"Silver Birch", Blade::silver_birch},
    {"River Birch", Blade::river_birch},
    {"Coconut Palm", Blade::coconut},
    {"Cuban Royal Palm", Blade::royal_palm},
    {"Chilean Wine Palm", Blade::wine_palm},
    {"Canary Island Date Palm", Blade::canary_palm},
    {"Date Palm", Blade::date_palm},
    {"Outeniqua Yellowwood", Blade::yellowwood},
    {"Silver Tree Fern", Blade::silver_fern},
    {"American Tulip Tree", Blade::tulip_tree},
    {"Ginkgo", Blade::ginkgo},
    {"Monkey Puzzle", Blade::monkey_puzzle},
    {"Dragon's Blood Tree", Blade::dragon_tree},
    {"Joshua Tree", Blade::joshua_tree},
    {"Cabbage Tree", Blade::cabbage_tree},
    {"Eastern Redbud", Blade::redbud},
    {"Small-leaved Lime", Blade::lime},
    {"Golden Chain Tree", Blade::golden_chain},
};

constexpr Word<Oak> oaks[] = {{"", Oak::none}, {"pointed", Oak::pointed}, {"waist", Oak::waisted}};

constexpr Word<Palm> palms[] = {
    {"red", Palm::red},   {"sugar", Palm::sugar},       {"trident", Palm::trident},
    {"star", Palm::star}, {"broad", Palm::broad},       {"silver", Palm::silver},
    {"fine", Palm::fine}, {"hawthorn", Palm::hawthorn}, {"rounded", Palm::rounded},
};

constexpr Word<WidthCurve> curves[] = {
    {"Dwarf Birch", {0.92, 0.43, 0.91, 0.21}},
    {"Cork Oak", {0.84, 0.46, 1.07, -0.11}},
    {"European Beech", {0.9, 0.57, 1.13, -0.26, 0.4, 7}},
    {"American Beech", {0.9, 0.57, 1.13, -0.26, 0.4, 7}},
    {"European Hornbeam", {0.9, 0.57, 1.13, -0.26, 0.4, 7}},
    {"Lenga Beech", {0.91, 0.46, 1.09, -0.15}},
    {"Black Alder", {0.91, 0.42, 0.71, 0.55}},
    {"Black Tupelo", {0.9, 0.46, 0.76, 0.45}},
    {"Common Box", {0.9, 0.46, 0.76, 0.45}},
    {"Argan Tree", {0.9, 0.46, 0.76, 0.45}},
    {"Japanese Zelkova", {0.87, 0.59, 1.2, -0.42, 0.34, 6}},
    {"Apple Tree", {0.87, 0.59, 1.2, -0.42, 0.34, 6}},
    {"Indian Banyan", {0.87, 0.44, 0.86, 0.24, 0.33, 10}},
    {"Southern Magnolia", {0.87, 0.44, 0.86, 0.24, 0.33, 10}},
    {"Moreton Bay Fig", {0.87, 0.44, 0.86, 0.24, 0.33, 10}},
    {"Rosemary", {0.84, 0.19, 0.8, 0.3}},
    {"Coast Banksia", {0.92, 0.32, 0.52, 0.81}},
    {"Old Man Banksia", {0.92, 0.32, 0.52, 0.81}},
    {"Golden Wattle", {0.75, 0.58, 0.69, 0.6}},
    {"Himalayan Rhododendron", {0.75, 0.58, 0.69, 0.6}},
    {"Lilly Pilly", {0.86, 0.59, 1.08, -0.2, 0.53, 6}},
    {"Surinam Cherry", {0.86, 0.59, 1.08, -0.2, 0.53, 6}},
    {"Chilean Firebush", {0.86, 0.59, 1.08, -0.2, 0.53, 6}},
    {"Orchid Tree", {0.92, 0.4, 1.12, -0.2}},
    {"Paper Birch", {0.89, 0.5, 1.23, -0.46, 0.32, 6}},
    {"Himalayan Birch", {0.86, 0.62, 1.13, -0.27, 0.54, 8}},
    {"Mountain Birch", {0.92, 0.48, 1.07, -0.17}},
    {"Quaking Aspen", {0.91, 0.45, 1.16, -0.38, 0.49, 6}},
    {"Kauri", {0.906, 0.26, 0.69, 0.58, 0.135, 12}},
    {"Outeniqua Yellowwood", {0.823, 0.44, 1.22, -0.59, 0.55, 7}},
};

const WidthCurve* curveOf(std::string_view blade) {
  for (const auto& [name, curve] : curves)
    if (name == blade) return &curve;
  return nullptr;
}

// The forms that are plain curves.
WidthCurve curveOf(Form form) {
  switch (form) {
    case Form::triangle: return {0.93, 0.245, 1.36, -1.24};
    case Form::diamond: return {0.92, 0.71, 1.47, -0.99};
    case Form::pointed: return {0.91, 0.64, 1.27, -0.69};
    case Form::ovate: return {0.91, 0.64, 1.29, -0.61};
    case Form::obovate: return {0.87, 0.48, 0.59, 0.75};
    case Form::mucronate: return {0.87, 0.56, 0.59, 0.75};
    case Form::oblong: return {0.87, 0.45};
    case Form::lance: return {0.83, 0.72, 1.28, -0.63};
    case Form::strap: return {0.8, 0.24, 1.16, -0.43};
    default: return {0.9, 0.64};
  }
}

// How far a position is from the closest whole number.
double fromWhole(double x) { return abs(x - rounded(x)); }

double saw(double x) { return x - floor(x); }

}  // namespace

double edgeOffset(Margin margin, double phase, double depth) {
  const double x = phase - floor(phase);
  switch (margin) {
    case Margin::serrate: return depth * (x - 0.72);
    case Margin::twice_serrate: return depth * (0.66 * x + 0.34 * (x * 3 - floor(x * 3)) - 0.66);
    case Margin::scalloped: return depth * (sin(x * PI) - 0.84);
    case Margin::spiny: return depth * (pow(abs(2 * x - 1), 0.62) - 0.64 + pow(abs(2 * x - 1), 14) * 0.41);
    case Margin::wavy: return depth * sin(phase * PI * 2);
    default: return 0;
  }
}

double WidthCurve::operator()(double f, double arch) const {
  const double width = scale * pow(arch, power) * (base + slope * f);
  return cut ? width * (1 - cut * pow(f, cut_power)) : width;
}

Design::Design(const Recipe& p)
    : recipe(p),
      profile(leafProfile(p)),
      shape(read(shapes, p.shape, Shape::other)),
      form(read(forms, profile.form, Form::other)),
      blade(read(blades, profile.blade, Blade::other)),
      oak(read(oaks, profile.oak, Oak::rounded)),
      palm(read(palms, profile.palm, Palm::none)),
      margin(read(margins, p.margin, Margin::entire)),
      venation(profile.arcuate && p.venation == "native" ? Venation::arcuate
                                                         : read(venations, p.venation, Venation::pinnate)),
      ribs(profile.ribs.value_or(8)),
      teeth(profile.teeth.value_or(0)),
      bend(profile.bend.value_or(0)),
      petiole(profile.petiole.value_or(0)),
      own_curve_(curveOf(profile.blade)),
      is_firm_(profile.blade == "Kauri" || profile.blade == "Outeniqua Yellowwood"),
      is_old_oak_(shape == Shape::oak && oak == Oak::none),
      acuminate_(p.leaf_form.empty() || p.leaf_form == "native" ? profile.acuminate.value_or(0) : 0) {}

// --- Along a strand ---------------------------------------------------------------

Strand Design::strandAt(int variant, double side, double v) const {
  Strand s;
  s.variant = variant;
  s.side = side;
  s.v = v;
  s.f = petiole ? clamp((v - petiole) / (0.999 - petiole)) : clamp((v - 0.069) / 0.93);
  s.arch = sin(PI * s.f);
  s.serration = 0.016 * sin(163 * v + variant) + 0.009 * sin(274 * v + side);
  layVeins(s);
  shapeEdge(s);
  finishEdge(s);
  return s;
}

void Design::layVeins(Strand& s) const {
  const double f = s.f, side = s.side;
  const int variant = s.variant;
  if (blade == Blade::english_oak) {
    s.drift = 0.12;
    s.shift = (0.17 * side + 0.083 * variant + 0.074 * sin(16 * f + variant)) / ribs;
  } else if (profile.gumBlade) {
    s.drift = 0.24;
    s.curve = 0.074;
    s.shift = 0.017 * side;
  } else if (is_old_oak_ && profile.deepSinus) {
    // Measured inward from the margin, so that the feet of opposite U-shaped bays stay close to the midrib.
    s.drift = profile.sweep.value_or(0) + 0.185 * (f - 0.28);
    s.shift = -(0.31 - 0.56 * f + 0.072 * side + 0.055 * sin(13 * f + variant + side)) / ribs;
  } else if (is_old_oak_ && profile.lobed) {
    s.drift = 0.045 + 0.036 * f;
    s.shift = (0.11 * side + 0.081 * sin(17 * f + variant + side)) / ribs;
  } else if (is_old_oak_) {
    s.drift = 0.147;
    s.shift = 0.017 * side;
  } else if (form != Form::none) {
    s.drift = 0.22 + 0.075 * variant;
    s.curve = 0.086;
    s.shift = 0.012 * side;
  } else {
    s.drift = 0.29 + 0.037 * variant;
    s.curve = 0.092;
    s.swing = 0.034 * sin(8 * f + variant);
    s.shift = 0.012 * side;
  }
}

// Whoever knows the leaf best decides: the lobes of an oak, the blade of the species, or its form.
void Design::shapeEdge(Strand& s) const {
  if (oak != Oak::none) shapeLobes(s);
  else if (!shapeBlade(s) && !shapeForm(s)) shapeUsual(s);
}

// The lobes turn towards the tip. Bays on opposite sides are shifted without moving the midrib, and a bur oak keeps
// its broad shoulders above the waist.
void Design::shapeLobes(Strand& s) const {
  const double f = s.f, side = s.side;
  const int variant = s.variant;
  s.rule = Rule::oak;
  s.depth = profile.depth.value_or(oak == Oak::waisted ? 0.54 : oak == Oak::pointed ? 0.57 : 0.46);
  s.phase = 0.17 * side + 0.074 * sin(16 * f + variant) + 0.083 * variant + 0.053 * sin(f * 27 + 1.3 * side) +
            0.036 * side * sin(f * 11 + variant);
  s.width = pow(s.arch, 0.43) * (0.73 + 0.32 * f);
  s.gain = 1 + 0.057 * sin(11 * f + side + variant) + 0.038 * sin(23 * f + side * 2);
  if (oak == Oak::pointed) {
    s.gain *= 1 - 0.28 * pow(f, 7);
  } else if (oak == Oak::waisted) {
    const double waist = 0.89 + 0.13 * f - 0.59 * exp(-square(f - 0.46) * 162);
    s.gain *= waist;
    s.lift = 0.16 * exp(-square(f - 0.732) * 63) * waist;
  } else if (blade == Blade::english_oak) {
    // The first pair of lobes turns back around the short stalk.
    const double ear = (f - 0.055 - 0.012 * side) / 0.062;
    s.least = 0.43 * std::sqrt(max(0.0, 1 - ear * ear));
  } else {
    s.lift = 0.18 * exp(-square(f - 0.064) * 490);
  }
}

bool Design::shapeBlade(Strand& s) const {
  const double f = s.f, arch = s.arch, side = s.side;
  const int variant = s.variant;
  if (blade == Blade::coconut || blade == Blade::royal_palm || blade == Blade::wine_palm) {
    const bool is_wine = blade == Blade::wine_palm;
    const double taper = is_wine ? 3.83 : blade == Blade::royal_palm ? 2.37 : 1.81;
    s.width = (is_wine ? 0.89 : 0.79) * pow(1 - pow(f, taper), 0.69) * (0.64 + 0.36 * (1 - pow(1 - f, 9)));
    if (blade == Blade::coconut && variant % 2) s.rule = Rule::coconut;
  } else if (blade == Blade::canary_palm || blade == Blade::date_palm) {
    s.width = (blade == Blade::date_palm ? 0.87 : 0.94) * pow(1 - f, 0.64) * (0.67 + 1.04 * f);
  } else if (blade != Blade::none && form == Form::lance && !is_firm_) {
    // A narrow sickle follows its midrib without leaving the picture.
    s.width = (0.87 - abs(bend) * 0.49) * pow(arch, 0.72) * (1.25 - 0.56 * f);
  } else if (own_curve_) {
    s.width = (*own_curve_)(f, arch);
  } else if (blade == Blade::cottonwood) {
    s.width = 0.94 * pow(min(f / 0.214, (1 - f) / 0.786), 0.86);
  } else if (blade == Blade::river_birch) {
    s.width = 0.92 * pow(min(f / 0.53, (1 - f) / 0.47), 0.75);
  } else if (blade == Blade::orange) {
    // The two wings on either side of the stalk taper into the blade.
    s.width = f < 0.134 ? 0.157 * sin(f * PI / 0.134) + 0.028 : 0.88 * pow(sin((f - 0.134) * PI / 0.866), 0.57);
  } else if (blade == Blade::sagebrush) {
    // Narrow and wedge-shaped, with three blunt teeth at the far end.
    s.width = 0.91 * pow(arch, 0.26) * (0.21 + 1.15 * f);
    s.phase = side * 0.22;
    s.rule = Rule::sagebrush;
  } else if (blade == Blade::silver_birch) {
    // Coarse and fine teeth in pairs follow the round shoulders into a long point.
    const double shoulder = 0.274 + 0.022 * side + 0.011 * variant;
    const double rise = min(1.0, f / shoulder), taper = max(0.0, (f - shoulder) / (1 - shoulder));
    s.width = 0.92 * pow(rise * (2 - rise), 0.66) * (1 - pow(taper, 1.55)) * (1 - 0.58 * square(taper));
    if (margin == Margin::native)
      s.width += edgeOffset(Margin::twice_serrate, f * 10 + 0.16 * side + 0.07 * variant, 0.108) * arch;
  } else {
    return false;
  }
  return true;
}

// Forms that are drawn like this whatever else the leaf is. A mixed shoot bears entire leaves, left and right mittens
// and some with three lobes.
bool Design::shapeForm(Strand& s) const {
  constexpr Form mixture[] = {Form::none, Form::mitten, Form::lobed, Form::mitten};
  const double f = s.f, arch = s.arch;
  switch (form == Form::mixed ? mixture[s.variant] : form) {
    case Form::rhombic: {
      // A short round foot and a much longer straight taper, with the shoulders at different heights.
      const double shoulder = 0.255 + 0.038 * s.side + 0.018 * s.variant, u = f / shoulder;
      s.width = 0.916 * (u < 1 ? pow(u * (2 - u), 0.48) : pow((1 - f) / (1 - shoulder), 0.83));
      return true;
    }
    case Form::fiddle:
      s.width = pow(arch, 0.41) * (0.72 + 0.43 * f - 0.37 * exp(-square(f - 0.44) * 48));
      return true;
    case Form::spoon:
      s.width = 0.95 * pow(arch, 0.42) * (0.25 + 1.6 * f * f);
      return true;
    case Form::bilobed:
      s.width = 0.92 * pow(arch, 0.33);
      return true;
    case Form::mitten:
      s.width = pow(arch, 0.57) * (0.64 + 0.14 * f);
      if (s.side == (s.variant == 3 ? -1 : 1))
        s.width += 0.38 * exp(-square(f - 0.45) * 93) - 0.27 * exp(-square(f - 0.55) * 137);
      return true;
    case Form::lobed:
      if (form == Form::mixed) {
        s.width = 0.61 * pow(arch, 0.56) + 0.38 * exp(-square(f - 0.46) * 98) - 0.22 * exp(-square(f - 0.57) * 111);
        return true;
      }
      s.width = 0.91 * pow(arch, 0.51);
      s.phase = 0.54 + 0.25 * sin(18 * f + s.variant);
      s.waves = profile.lobes.value_or(2);
      s.depth = profile.depth.value_or(0.49);
      s.rule = Rule::lobed;
      return true;
    default: return shapeNative(s);
  }
}

// Trees of New Zealand: `giantForms` in giants-models.js.
bool Design::shapeNative(Strand& s) const {
  const double f = s.f, side = s.side;
  const int variant = s.variant;
  switch (form) {
    case Form::red_beech:
      // Broad, with a few deep, sharp and unequal teeth that point forward.
      s.width = 0.93 * std::sqrt(s.arch) * (1.12 - 0.26 * f);
      s.phase = 0.21 * side + 0.13 * variant;
      s.depth = (0.24 + 0.05 * sin(5 * f + variant)) * clamp(6 * f) * (1.05 - 0.3 * f);
      s.rule = Rule::red_beech;
      return true;
    case Form::hard_beech: {
      // Thicker and more even, with a blunt tip and shallow round teeth.
      const double wave = pow(sin(PI * saw(f * 9 + 0.18 * side + 0.1 * variant)), 0.7);
      s.width = 0.92 * pow(sin(PI * clamp(0.02 + 0.93 * f)), 0.44) * (0.95 + 0.12 * f) *
                (1 - 0.105 * (1 - wave) * clamp(5 * f));
      return true;
    }
    case Form::mountain_beech:
      // A small, entire triangle with a heart-shaped foot, drawn out to a point.
      s.width = 0.94 * std::sqrt(min(1.0, f / 0.16)) * pow(1 - pow(clamp((f - 0.12) / 0.88), 1.45), 0.92);
      return true;
    case Form::black_beech:
      s.width = 0.93 * pow(s.arch, 0.37);
      return true;
    case Form::celery: {
      // One wedge of the flat shoots of tānekaha, with lobes along the outer margin.
      const double wedge = 0.97 * pow(min(1.0, f / (0.66 + 0.04 * side)), 1.12);
      const double top = pow(clamp((1 - f) / 0.3), 0.55), lobe = saw(f * 4.4 + 0.24 * side + 0.17 * variant);
      s.width = min(wedge, 0.97 * top) * (1 - 0.46 * pow(lobe, 1.3) * clamp((f - 0.24) * 4));
      return true;
    }
    case Form::toatoa: {
      const double lobe = 0.5 - 0.5 * cos(2 * PI * (f * 4.2 + 0.2 * side + 0.21 * variant));
      s.width = 0.95 * pow(min(1.0, f / 0.64), 0.95) * pow(clamp((1 - f) / 0.36), 0.42) *
                (1 - 0.24 * lobe * lobe * clamp((f - 0.34) * 5));
      return true;
    }
    case Form::rewarewa:
      // A stiff strap with parallel sides and coarse, blunt teeth.
      s.width = 0.94 * pow(min(1.0, f / 0.2), 0.75) * pow(clamp((1 - f) / 0.17), 0.52) *
                (1 - 0.25 * saw(f * 12 + 0.31 * side + 0.13 * variant) * clamp((f - 0.08) * 7));
      return true;
    default: return false;
  }
}

void Design::shapeUsual(Strand& s) const {
  const double f = s.f, arch = s.arch, side = s.side;
  const int variant = s.variant;
  if (shape == Shape::round) {
    s.width =
        form == Form::notched
            ? 0.89 * pow(arch, 0.4) * (0.64 + 0.71 * f) + 0.022 * sin(f * teeth * PI * 2 + variant)
            : 0.94 * pow(arch, 0.53) * (1.12 - 0.49 * f) + 0.023 * sin(f * (teeth ? teeth : 18) * PI * 2 + variant);
  } else if (profile.gumBlade) {
    const double adult = (variant % 2 ? 0.84 : 0.91) * pow(arch, 0.62 + 0.34 * f) * (1.13 - 0.32 * f);
    const double juvenile = 0.91 * pow(arch, 0.46) * (1.03 - 0.16 * f);
    s.width = mix(adult, juvenile, profile.gumJuvenile.value_or(0));
    s.rule = Rule::gum;
  } else if (form == Form::none && (shape == Shape::wattle || shape == Shape::lance || shape == Shape::frond)) {
    s.width = 0.9 * pow(arch, 0.63) * (0.99 + 0.18 * sin(f * PI * 2));
    s.rule = Rule::narrow;
  } else if (is_old_oak_) {
    shapeBays(s);
  } else if (form == Form::none) {
    s.width = 0.87 * pow(arch, 0.74) * (1.28 - 0.56 * f);
    s.rule = Rule::serrated;
  } else {
    double tooth = teeth && margin == Margin::native ? 0.026 * cos(f * PI * 2 * teeth + 0.44 * side + variant) +
                                                           0.012 * cos(f * PI * 4 * teeth + variant)
                                                     : 0;
    if (form == Form::hackberry) {
      // The broader half reaches further down the stalk than the other.
      const double shift = side * (variant % 2 ? 1 : -1), base = 0.026 * (1 + shift);
      const double along = clamp((f - base) / (1 - base));
      s.width = pow(sin(PI * along), 0.48) * (1.34 - 1.25 * along - 0.044 * shift);
      tooth *= clamp((along - 0.26) * 6) * clamp((1 - along) * 10);
    } else if (form == Form::elm) {
      // Unequal at the foot, with teeth of two sizes along both edges.
      const double base = 0.054 * (1 + side * (variant % 2 ? 1 : -1));
      const double along = clamp((f - base) / (1 - base));
      s.width = along ? 0.91 * pow(sin(PI * along), 0.56) * (1.27 - 0.61 * along) : -0.05;
    } else if (form == Form::chestnut) {
      s.width = pow(arch, 0.54) * (1 - 0.33 * f) + 0.09 * pow(0.5 + 0.5 * cos(f * teeth * PI * 2), 6);
    } else {
      s.width = curveOf(form)(f, arch);
    }
    s.width += tooth;
    s.limit = 0.94 - bend * arch;
    s.rule = Rule::toothed;
  }
}

// Oaks that are described by the number and depth of their lobes alone.
void Design::shapeBays(Strand& s) const {
  const double f = s.f, arch = s.arch, side = s.side, lobes = profile.lobes.value_or(0);
  const int variant = s.variant;
  if (profile.deepSinus) {
    s.width = pow(arch, 0.53) * (0.89 + 0.24 * f);
    s.phase = side * 0.3;
    s.depth = profile.depth.value_or(0);
    if (f > 0.69) {
      s.limit = (1 - f) * 3.9 + 0.125 * exp(-square(f - 0.939) * 3100);
      s.least = 0.33 * sin(PI * (f - 0.69) / 0.31);
    }
    s.rule = Rule::deep_bays;
  } else if (profile.lobed) {
    // Round shoulders, and bays whose depth and direction vary.
    s.width = pow(arch, 0.39) * (0.65 + 0.56 * f);
    s.phase = side + variant;
    s.depth = profile.depth.value_or(0) * (0.91 + 0.14 * sin(13 * f + variant + side));
    s.rule = Rule::round_bays;
  } else if (profile.pointed) {
    s.width = pow(arch, 0.44);
    s.phase = 0.43 * side + 0.2 * variant;
    s.waves = lobes ? 2 * lobes : 8.6;
    s.depth = profile.depth.value_or(0.64);
    s.rule = Rule::pointed_lobes;
  } else {
    s.width = pow(arch, 0.49) * (0.72 + 0.53 * f);
    s.phase = 0.53 * side + 0.18 * sin(23 * f);
    s.waves = (lobes ? 2 * lobes : 9.4) + variant * 0.59;
    s.depth = profile.depth.value_or(0.288);
    // Bur oak has deep bays in the middle, below a broad lobe at the tip.
    if (profile.waist) s.gain = 0.82 + 0.27 * f - 0.54 * exp(-square(f - 0.49) * 155);
    s.rule = Rule::scalloped;
  }
}

// What somebody wants of the tip and the margin, on top of everything else.
void Design::finishEdge(Strand& s) const {
  const double f = s.f;
  if (acuminate_) {
    const double tip = clamp((1 - f) / acuminate_);
    s.point = 0.27 + 0.73 * tip * tip * (3 - 2 * tip);
  }
  if (margin != Margin::native)
    s.offset = edgeOffset(margin, f * (teeth ? teeth : 12) + 0.19 * s.side, recipe.tooth_depth);
  s.stretch = 1 + recipe.taper * (f - 0.5) + s.side * recipe.asymmetry * s.arch;
  if (recipe.apex > 0) s.apex = 1 - 0.91 * clamp((f - 1 + recipe.apex) * 2 / recipe.apex);
}

// --- At a spot --------------------------------------------------------------------

double Design::widthAt(const Spot& spot) const {
  const Strand& s = spot.strand;
  const double x = spot.x, f = s.f;
  double width = s.width;
  switch (s.rule) {
    case Rule::fixed: break;
    case Rule::serrated: width += spot.serration; break;
    case Rule::narrow: width += spot.serration * 0.26; break;
    case Rule::gum: width += 0.11 * spot.serration; break;
    case Rule::toothed: width = min(s.limit, width + 0.004 * (spot.speck - 0.5)); break;
    case Rule::scalloped: {
      const double scallop = cos((f - 0.115 * x) * PI * s.waves + s.phase);
      width *= 0.75 + s.depth * 0.5 * scallop - 0.037 * cos(2 * std::acos(scallop));
      width = (width + spot.serration * 0.3) * s.gain;
      break;
    }
    case Rule::pointed_lobes: {
      const double wave = (f - 0.19 * x) * PI * s.waves + s.phase;
      width *= 0.58 + s.depth * 0.5 * pow(0.5 + 0.5 * cos(wave), 1.7) + 0.084 * cos(3 * wave);
      break;
    }
    case Rule::deep_bays: {
      const double phase = 2 * PI * s.lateral(x) * ribs, bay = 0.5 - 0.5 * cos(phase);
      const double tooth = 0.184 * pow(0.5 + 0.5 * cos(4 * phase + s.phase), 4) * (1 - bay);
      width *= 0.88 - s.depth * pow(bay, 1.28) * 0.87 + tooth;
      width = min(s.limit, max(width, s.least));
      break;
    }
    case Rule::round_bays: {
      const double phase = s.lateral(x) * ribs * 2 * PI, bay = pow(0.5 - 0.5 * cos(phase), 2.7);
      width *= 0.94 - s.depth * bay + profile.secondary.value_or(0) * (1 - bay) * cos(2.6 * phase + s.phase + 9 * x);
      break;
    }
    case Rule::oak: {
      const bool is_pointed = oak == Oak::pointed;
      const double lobes = profile.lobes.value_or(is_pointed ? 5 : 4);
      const double d = fromWhole((f - (is_pointed ? 0.182 : 0.12) * x) * lobes + s.phase) * 2;
      const double wave = is_pointed ? pow(1 - d, 0.79) + 0.176 * sin(3.9 * PI * d) * sin(PI * d)
                                     : pow(max(0.0, 1 - d * d), 0.65);
      width = max(s.least, width * (1 - s.depth + s.depth * wave) * s.gain + s.lift);
      break;
    }
    case Rule::lobed: {
      const double wave = cos((f - 0.175 * x - 0.031 * s.side) * PI * 2 * s.waves + s.phase);
      width *= 1 - s.depth * pow(0.5 + 0.5 * wave, 2.65);
      break;
    }
    case Rule::sagebrush:
      if (f > 0.934 + 0.058 * cos(7.5 * x + s.phase)) width = 0;
      break;
    case Rule::coconut:
      // The longer leaflets are split a little at the tip.
      if (f > 0.983 - 0.138 * exp(-x * 24)) width = 0;
      break;
    case Rule::red_beech: width *= 1 - s.depth * saw((f - 0.09 * x) * 6.6 + s.phase); break;
  }
  return min(0.974, (width * s.point + s.offset) * s.stretch * s.apex);
}

double Design::veinPattern(const Spot& spot, double width) const {
  const double x = spot.x, f = spot.strand.f, fine = recipe.vein_width;
  double q = f - 0.27 * x - 0.11 * x * x + 0.009 * spot.speck;
  switch (venation) {
    case Venation::parallel: q = x * (0.67 + 0.26 * f); break;
    case Venation::palmate: q = std::atan2(spot.across, (f - 0.095) * 1.53) / PI; break;
    case Venation::arcuate: q = f - 0.64 * x * x - 0.14 * x; break;
    case Venation::forked: {
      const double radius = std::hypot(x, f), angle = std::atan2(x, f) * ribs;
      return 0.8 * exp(-abs(sin(angle * (radius > 0.66 ? 4 : radius > 0.31 ? 2 : 1))) * 9 / fine);
    }
    default: break;
  }
  const double rib = exp(-fromWhole(q * ribs) * 23 / fine);
  const double border = venation == Venation::marginal ? exp(-abs(x - width * 0.89) * 57 / fine) : 0;
  return exp(-x * 64 / fine) + 0.72 * rib * (1 - 0.6 * x) + 0.81 * border +
         0.137 * exp(-abs(sin(133 * q + 35 * x + spot.speck)) * 8);
}

}  // namespace treegen::leaf
