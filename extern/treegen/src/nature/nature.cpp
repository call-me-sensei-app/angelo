#include <stdexcept>

#include "nature/reliefs.hpp"
#include "nature/forms.hpp"
#include "plant.hpp"

namespace treegen {

using std::abs, std::cos, std::exp, std::max, std::min, std::pow, std::sin;

namespace {

// Whoever knows a form better goes first: those that go by the form, then by the collection, then by the kind.
constexpr Form (*families[])(const Row&) = {
    alpineForm, newZealandScrubForm, newZealandFernForm, wildForm, dewForm, cushionForm, fieldForm, pondForm,
    jungleForm, tropicForm, bowerForm, clippedForm,
    paramoForm, brazilForm, thicketForm, outcropForm, madagascarFlowerForm, madagascarWaterForm, understoryForm,
    ecuadorGroundForm, ecuadorOrchidForm, ecuadorEpiphyteForm, ecuadorFernForm,
    reefForm, tidelineForm, marshForm, woodlandFungusForm, carpetForm, epiphyteForm, edibleForm,
    aridForm, canopyForm, forestFloorForm, gardenForm, waterForm,
};

// What the pictures of a species look like, and the noise they are made of. From nature/texture.js.
class Painter {
 public:
  Painter(const Recipe& recipe, const Row& nature);
  Canvas paint(int n) const;

 private:
  // One texel. Each function below changes it for one of the four tiles.
  struct Texel {
    double u, v, q;             // q is the distance from the middle, from 0 to 1
    double grain, warp, cloud;  // noise from fine to coarse, around 0
    double elevation, shade, polish = 0, red = 0, blue = 0;
  };
  void paintBark(Texel& x) const;
  void paintStem(Texel& x) const;
  void paintLeaf(Texel& x) const;
  void paintVeins(Texel& x) const;
  void paintPetal(Texel& x) const;
  void paintFruit(Texel& x) const;
  void paintCoral(Texel& x) const;

  const Recipe& p_;
  Noise field_;
  std::string_view kind_, form_;
  bool is_timber_, is_fungus_, is_shell_, is_coral_, is_parallel_, is_broad_, is_waxy_, is_lobed_, is_barked_;
  bool is_hosted_, is_freckled_, is_glossy_;
  double satin_, gills_, ribs_;
  std::optional<CoralChannels> channels_;
  std::optional<MorelPits> pits_;
  std::optional<WoolRosettes> wool_;
  std::optional<LeafCarpet> carpet_;
};

Painter::Painter(const Recipe& recipe, const Row& nature)
    : p_(recipe), field_(recipe.seed + 13), kind_(nature.text("kind")), form_(nature.text("form")) {
  is_timber_ = kind_ == "debris" || form_ == "drift";
  is_fungus_ = kind_ == "fungus";
  is_shell_ = kind_ == "shore" && !is_timber_ && form_ != "wrackline";
  is_coral_ = kind_ == "reef" && form_ != "bubble";
  is_parallel_ =
      isOneOf(kind_, {"bamboo", "marine", "succulent", "epiphyte", "marsh"}) ||
      isOneOf(form_, {"banana", "ti", "cane", "tulip", "cattail", "espeletia"}) ||
      // Radial blades run U around the stalk, so parallel ribs become spokes.
      isOneOf(form_, {"lily", "lotus", "nouchali", "whiteLotus", "hydrocleys", "victoria", "cotton", "redcurrant",
                      "blackcurrant", "gooseberry", "cloudberry", "harakeke", "wharariki"}) ||
      // `alpineParallel` in nature/new-zealand-alpine.js.
      isOneOf(form_, {"alpineLyallii", "alpineHortensia", "alpineCirratum", "alpineIxioides", "alpineSemicordata",
                      "alpineAurea", "alpineFragrans", "alpineCorymbifera", "alpineSpeciosum", "alpineRossii"});
  is_broad_ = kind_ == "tropical" || kind_ == "plantation" || form_ == "waterLettuce";
  // Waxy skins, fleshy leaves and orchid petals have only a faint fine grain.
  is_waxy_ = isOneOf(kind_, {"cactus", "succulent", "epiphyte", "tropical", "ornamental", "climber"});
  is_lobed_ = form_ == "monstera" || form_ == "split";
  is_barked_ = form_ == "log" || form_ == "mossLog";
  is_hosted_ = isOneOf(form_, {"oyster", "shelf", "sulphur"});
  is_freckled_ = nature.is("collection", "epiphytes");
  is_glossy_ = kind_ == "tropical" || form_ == "pothos" || form_ == "napuka";
  satin_ = isOneOf(kind_, {"aquatic", "berry", "marsh", "herb", "moss", "plantation", "carnivorous"}) ||
                   isOneOf(form_, {"rose", "peony", "dahlia", "marigold", "globose"})
               ? 0.35
               : 1;
  gills_ = form_ == "deceiver" ? 20 : form_ == "chanterelle" ? 26 : form_ == "oyster" ? 34 : 58;
  ribs_ = 6 + std::fmod(p_.seed, 8);
  const double seed = std::fmod(p_.seed, 97);
  if (form_ == "brain") channels_.emplace(p_.seed, int(nature.number("count")));
  if (form_ == "morel") pits_.emplace(p_.seed);
  if (form_ == "alpineEximia") wool_.emplace(seed);
  if (kind_ == "landscaping" && form_ != "lawn") {
    const bool is_spiral = form_ == "spiral";
    carpet_.emplace(seed, is_spiral ? 27 : 12, is_spiral ? 0.2 : 0.52);
  }
}

// Blocky ridges between deep, wandering furrows.
void Painter::paintBark(Texel& x) const {
  const double plate = min(1.0, 1.5 * field_.cells(x.u + 0.02 * x.warp + 0.012 * x.cloud, x.v + 0.03 * x.cloud, 21, 7));
  const double furrow = exp(-plate * 6), fibre = field_.noise(x.u + 0.02 * x.warp, x.v, 83, 21) - 0.5;
  x.elevation += 0.3 * plate + 0.24 * fibre - 0.5 * furrow;
  x.shade += 0.3 * fibre + 0.12 * plate - 0.46 * furrow + 0.2 * x.warp;
}

void Painter::paintStem(Texel& x) const {
  const double fibre = field_.noise(x.u + 0.017 * x.warp, x.v, 43, 5);
  const double crack = max(0.0, 0.35 - fibre) * (kind_ == "cactus" ? 0.2 : is_waxy_ ? 0.6 : 1);
  if (is_waxy_) x.elevation -= 0.1 * fibre + 0.17 * x.warp + 0.08 * x.cloud;
  x.elevation += 0.24 * fibre - (is_timber_ ? 1.16 : 0.36) * crack;
  x.shade += (is_timber_ ? 0.21 : 0.11) * (fibre - 0.55) - crack * (is_timber_ ? 1.18 : 0.3);
  if (!is_timber_) return;
  const double tear = field_.cells(x.u + 0.014 * x.cloud + 0.023 * x.warp, x.v, 22, 5);
  const double split = exp(-13 * tear) * (0.76 + x.warp + 0.46 * x.grain);
  const double splinter = field_.noise(x.u + 0.009 * x.cloud, x.v, 113, 12) - 0.5;
  x.elevation += 0.42 * splinter - 0.57 * split;
  x.shade += 0.43 * splinter - 0.58 * split + 0.25 * x.warp;
}

void Painter::paintLeaf(Texel& x) const {
  const double u = x.u, v = x.v;
  if (form_ == "lettuce") {
    const double fleck = field_.noise(u, v, 42, 41) - 0.5;
    x.elevation += 0.13 * fleck;
    x.shade += 0.11 * fleck + 0.16 * x.warp;
  } else if (carpet_) {
    const auto [light, height] = (*carpet_)(u, v);
    x.shade = light + 0.05 * x.cloud;
    x.elevation = height + 0.05 * x.grain;
  } else if (form_ == "lawn") {
    const double blade = field_.noise(u + 0.03 * x.warp, v, 26, 107) - 0.5;
    x.elevation += 0.5 * blade;
    x.shade += 0.7 * blade + 0.12 * x.warp;
  } else if (form_ == "mossLog") {
    const double tuft = field_.noise(u, v, 73, 67) - 0.5, star = min(1.0, 1.6 * field_.cells(u, v, 47, 45));
    x.elevation += 0.4 * star + 0.3 * tuft;
    x.shade += 0.42 * tuft + 0.26 * star - 0.16;
  } else if (form_ == "barnacle" || form_ == "mussel") {
    const double pit = field_.noise(u, v, 47, 43) - 0.5;
    x.elevation += 0.5 * pit + 0.3 * x.grain;
    x.shade += 0.4 * pit + 0.3 * x.warp + 0.2 * x.grain;
  } else if (is_hosted_) {
    // Bark of the wood that carries the brackets.
    const double ridge = min(1.0, 1.6 * field_.cells(u + 0.05 * x.warp + 0.02 * x.cloud, v, 21, 5));
    const double crack = exp(-ridge * 6);
    x.elevation += 0.2 * field_.noise(u, v, 61, 30) + 0.2 * ridge - 0.5 * crack;
    x.shade += 0.34 * (field_.noise(u, v, 57, 23) - 0.5) + 0.12 * ridge - 0.42 * crack;
  } else {
    paintVeins(x);
  }
}

void Painter::paintVeins(Texel& x) const {
  const double q = x.q;
  const double coordinate = is_parallel_ ? x.u * 18 + 0.13 * sin(7 * x.v) : x.v * ribs_ - q * 0.98 - q * q * 0.42;
  const double rib = exp(-q * 58) + pow(max(0.0, cos(2 * PI * coordinate)), 12) * 0.54;
  const double network = exp(-field_.cells(x.u, x.v, 27, 33) * 16);
  if (is_waxy_) x.elevation -= 0.16 * x.warp + 0.09 * x.cloud;
  // Each lobe of a divided leaf has this whole tile, so its relief is fainter.
  x.elevation += (is_lobed_ ? 0.12 : is_waxy_ ? 0.4 : 0.74) * (0.26 * rib + 0.108 * network);
  x.shade += p_.veins * (0.124 * rib + 0.047 * network - 0.032);
  if (!is_broad_) return;
  const double midrib = exp(-q * (25 + 36 * x.v)), vein = midrib + rib * 0.67 * (1 - q * 0.72) + 0.42 * network;
  x.shade += p_.veins * (0.19 * vein + 0.13 * x.warp - 0.054);
  x.elevation += (is_waxy_ ? 0.09 : 0.18) * vein;
}

void Painter::paintPetal(Texel& x) const {
  if (is_fungus_ && form_ != "mane") {
    // Gills or ridges with deep gaps. Only the ridges of the chanterelle fork.
    const bool forks = form_ == "chanterelle";
    const double fork = forks ? 0.7 * x.warp + 0.3 * sin(7 * x.v) : 0;
    const double gill = 0.5 + 0.5 * cos(2 * PI * (x.u * gills_ + fork));
    x.elevation += 0.3 * gill;
    x.shade = 0.95 - (forks ? 0.16 : 0.36) * pow(1 - gill, 1.6) + 0.05 * x.cloud;
  } else if (form_ == "acorns") {
    // Overlapping, downy scales of the cup in alternating rows.
    const double row = x.v * 11, along = x.u * 24 + 0.5 * std::fmod(std::floor(row), 2), y = std::fmod(row, 1);
    const double tip = 1 - min(1.0, square(abs(std::fmod(along, 1) - 0.5) * 2));
    const double scale = y < 0.45 + 0.5 * tip ? 0.4 + 0.6 * y : 0.05;
    x.elevation = 0.25 + 0.55 * scale + 0.08 * x.grain;
    x.shade = 0.62 + 0.42 * scale + 0.2 * x.grain;
  } else {
    const double pleat = sin(x.u * 95 + 5 * x.v + x.warp) * (is_waxy_ ? 0.1 : satin_);
    if (is_waxy_) {
      x.elevation -= 0.17 * x.warp + 0.11 * x.cloud;
      x.shade += 0.045 - 0.06 * x.warp;
    }
    x.elevation += pleat * 0.097 + x.grain * (is_waxy_ ? 0.012 : 0.07 * satin_);
    x.shade += 0.045 * pleat - 0.048 * pow(1 - x.v, 3);
  }
  if (is_freckled_) x.shade -= max(0.0, field_.noise(x.u, x.v, 34, 31) - 0.61) * square(1 - x.v) * 0.4;
}

// Open pores on sponges, small raised corallites on stony corals.
void Painter::paintCoral(Texel& x) const {
  const bool is_barrel = form_ == "barrelSponge", is_sponge = form_ == "tube" || is_barrel;
  const double dot = max(0.0, field_.noise(x.u, x.v, is_barrel ? 109 : 93, is_barrel ? 37 : 89) - 0.56);
  x.elevation += 0.12 * x.cloud + (is_sponge ? -1.5 : 0.9) * dot;
  x.shade += 0.063 * x.cloud + (is_sponge ? -1.1 : 0.3) * dot;
  if (!channels_) return;
  const double channel = (*channels_)((x.u - 0.024) / 0.952, (x.v - 0.024) / 0.952);
  x.elevation += 0.54 * (channel - 0.45);
  x.shade *= 0.59 + 0.7 * channel;
}

void Painter::paintFruit(Texel& x) const {
  const double u = x.u, v = x.v, grain = x.grain, warp = x.warp, cloud = x.cloud;
  if (form_ == "whipcord") {
    // Crossed pairs of pointed scale leaves, each over the pair above.
    const double row = v * 12, y = std::fmod(row, 1);
    const double across = abs((std::fmod(u * 2 + 0.5 * std::fmod(std::floor(row), 2), 1) - 0.5) * 2);
    const double edge = 0.25 + 0.6 * (1 - across * across), rim = max(0.0, 1 - abs(y - edge) * 7);
    x.shade += 0.34 * y - 0.12 - 0.62 * rim * (y > edge ? 1 : -0.35);
    x.elevation = 0.45 + 0.3 * (1 - y) + 0.12 * grain - 0.25 * rim;
  } else if (wool_) {
    const auto [light, height] = (*wool_)(u + 0.012 * cloud, v + 0.012 * warp);
    x.shade = light + 0.16 * grain;
    x.elevation = height + 0.16 * grain;
  } else if (form_ == "lithops") {
    const double channel = field_.cells(u + 0.019 * cloud, v, 28, 9);
    const double spot = min(1.0, 4 * channel) * clamp((v - 0.53) * 6);
    x.shade += 0.11 * cloud - spot * (0.33 - 0.18 * grain);
    x.elevation -= 0.054 * spot;
  } else if (form_ == "bubble") {
    x.elevation = 0.5 + 0.06 * cloud;
    x.shade = 0.96 + 0.07 * cloud;
    x.polish = 0.2;
  } else if (is_coral_) {
    paintCoral(x);
  } else if (is_shell_ && form_ != "cockle") {
    // Smooth, glossy shell with faint growth lines.
    const double gain = form_ == "snail" ? 0.35 : form_ == "mussel" ? 0.4 : form_ == "barnacle" ? 0.9 : 0.8;
    const double lines = sin(140 * v + 3 * warp) * (0.6 + cloud);
    x.elevation = 0.5 + gain * (0.05 * lines + 0.08 * grain) + 0.05 * cloud;
    x.shade = 0.95 + gain * (0.04 * lines + 0.07 * grain) + 0.08 * cloud;
  } else if (is_shell_) {
    const double lines = sin(201 * v + 2 * warp + 0.61 * sin(u * 19));
    x.elevation += 0.082 * lines;
    x.shade += 0.06 * lines + 0.063 * sin(47 * v + warp);
  } else if (kind_ == "lichen") {
    const double ridges = exp(-field_.cells(u, v, 11, 15) * 9);
    x.elevation += 0.24 * ridges;
    x.shade += 0.22 * ridges - 0.094;
  } else if (pits_) {
    const double rim = (*pits_)((u - 0.024) / 0.952, (v - 0.024) / 0.952);
    x.elevation -= 0.42 * rim;
    x.shade -= 0.4 * rim;
  } else if (form_ == "shelf") {
    // Crisp concentric zones. V runs from the wood to the pale margin.
    const double at = v * 9.4 + 0.55 * warp + 0.16 * cloud, step = std::floor(at);
    const double tone = std::fmod(abs(sin(step * 12.9898 + 4.1) * 43.7), 1), velvet = field_.noise(u, v, 70, 60) - 0.5;
    const bool is_margin = v > 0.93;
    const double zone = is_margin ? 1 : 0.42 + 0.56 * tone - 0.16 * exp(-min(at - step, step + 1 - at) * 16);
    x.elevation += 0.12 * velvet + 0.1 * tone;
    x.shade = zone + 0.1 * velvet;
    x.red = is_margin ? 0 : 0.1 * (tone - 0.4);
    x.blue = is_margin ? 0 : -0.16 * (tone - 0.55);
  } else if (form_ == "puff") {
    // Conical warts with smaller grains between them, wearing off below.
    const double wart = pow(min(1.0, 1.7 * field_.cells(u, v, 64, 46)), 1.5) * clamp(v * 3 - 0.5);
    const double grit = min(1.0, 2 * field_.cells(u, v, 130, 90));
    x.elevation += 0.62 * wart + 0.12 * grit;
    x.shade += 0.2 * wart + 0.06 * grit - 0.12;
  } else if (is_fungus_) {
    const double smooth = isOneOf(form_, {"sulphur", "oyster", "elfcup", "deceiver", "violet"}) ? 0.4 : 1;
    x.elevation = 0.49 + smooth * (x.elevation - 0.49 - 0.12 * max(0.0, cloud));
    x.shade -= 0.13 * smooth * max(0.0, cloud);
  } else if (form_ == "acorns") {
    const double stripe = field_.noise(u + 0.014 * warp, v, 47, 3) - 0.5;
    x.elevation = 0.5 + 0.05 * stripe;
    x.shade = 0.95 + 0.2 * stripe + 0.06 * warp;
    x.polish = 0.42;
  } else if (form_ == "husks" || form_ == "cones") {
    const double fibre = field_.noise(u, v, 61, 9) - 0.5;
    x.elevation = 0.5 + 0.2 * fibre + 0.1 * grain;
    x.shade = 0.95 + 0.16 * fibre + 0.08 * warp;
    x.polish = form_ == "husks" ? 0.14 : 0.1;
  } else if (is_timber_) {
    const double ring = sin(112 * v + 1.6 * warp + sin(u * PI * 6));
    x.elevation += ring * 0.17;
    x.shade += ring * 0.093;
  } else if (is_waxy_) {
    x.elevation = 0.5 + 0.06 * grain + 0.04 * cloud;
    x.shade = 0.97 + 0.05 * grain + 0.05 * cloud;
  } else {
    x.elevation += 0.22 * grain;
    x.shade += 0.11 * grain;
  }
}

// Colours are in the mesh, so that stems, margins and flowers share one picture of four reliefs: stem, leaf, petal
// and fruit. Shapes keep away from the border of a tile, which protects the smaller copies.
Canvas Painter::paint(int n) const {
  Canvas canvas(n);
  for (int y = 0; y < n; y++)
    for (int x = 0; x < n; x++) {
      const int tile = (x >= n / 2) + (y >= n / 2) * 2;
      const double u = std::fmod((x + 0.5) * 2 / n, 1), v = std::fmod((y + 0.5) * 2 / n, 1);
      const double grain = field_.noise(u, v, 89, 101) - 0.5, warp = field_.noise(u, v, 6, 9) - 0.5,
                   cloud = field_.noise(u, v, 12, 19) - 0.5;
      Texel texel{u, v, abs(u - 0.5) * 2, grain, warp, cloud, 0.49 + 0.083 * grain + 0.15 * cloud + 0.23 * warp,
                  0.943 + 0.087 * cloud + 0.072 * grain + 0.096 * warp};
      if (tile == 0) is_barked_ ? paintBark(texel) : paintStem(texel);
      else if (tile == 1) paintLeaf(texel);
      else if (tile == 2) paintPetal(texel);
      else paintFruit(texel);
      const auto at = size_t(y) * size_t(n) + size_t(x);
      canvas.height[at] = float(clamp(0.5 + (texel.elevation - 0.5) * (p_.veins / 0.74)));
      const double height = canvas.height[at], gloss = is_glossy_ && tile == 1 ? 0.24 : 0;
      canvas.albedo[at * 4] = toByte((texel.shade + texel.red) * 255);
      canvas.albedo[at * 4 + 1] = toByte((texel.shade + 0.015 * cloud) * 255);
      canvas.albedo[at * 4 + 2] = toByte((texel.shade - 0.02 * warp + texel.blue) * 255);
      canvas.albedo[at * 4 + 3] = 255;
      canvas.orm[at * 4] = toByte(205 + height * 55);
      canvas.orm[at * 4 + 1] =
          toByte(255 * max(0.16, p_.roughness - texel.polish - gloss + 0.082 * grain + 0.11 * cloud));
      canvas.orm[at * 4 + 3] = toByte(255 * height);
    }
  return canvas;
}

}  // namespace

Plant growNature(const Recipe& recipe) {
  const Row& nature = tables::nature(recipe.species);
  Form draw = nullptr;
  for (const auto& family : families)
    if (!draw) draw = family(nature);
  if (!draw) throw std::logic_error("Nobody knows how to draw " + recipe.species);
  Brush brush(recipe, nature);
  draw(brush);
  Part part;
  part.mesh = brush.finish();
  // Nothing here is cut out by alpha or lets light through like a leaf.
  part.maps = finishMaps(Painter(recipe, nature).paint(int(recipe.resolution)), Surface::leaf, false);
  Plant plant;
  plant.push_back(std::move(part));
  return plant;
}

}  // namespace treegen
