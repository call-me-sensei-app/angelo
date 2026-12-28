// Bark as a field that repeats: how deep its grooves are and how it is coloured at any spot of a trunk. The same
// field shapes the corners of the trunk and paints its pictures. Ported from bark.js.
#pragma once
#include <array>
#include <functional>
#include <optional>
#include <string_view>

#include "../maths.hpp"
#include "../recipe.hpp"

namespace treegen {

// Shares of the three channels of a colour.
using Tint = std::array<double, 3>;

// What the bark is like at one spot.
struct BarkSample {
  double x = 0, y = 0;                            // the spot itself, moved to where the grain bends to
  double drift = 0, grain = 0, chip = 0, grit = 0;  // noise around zero, from broad to fine
  double face = 0;                                // how far a plate stands out, from 0 to 1
  double edge = 1;                                // how far it is to the next split
  double wound = 0, core = 0, rings = 0, collar = 0, scar = 0;  // what is left of a lost branch, zero elsewhere
  double groove = 0, relief = 0;                  // depth of a crack, and how far the surface stands out
  double stain = 0, fleck = 0, peel_roughness = 0;  // lighter or darker, and how much of a lower layer shows
  double ink = 0;                                 // where a larva has left its trail
  std::optional<Tint> tint;                       // of the layer that shows, if its pattern colours it
};

// Finds the groove, relief and colour of a spot whose noise and scars are known already.
using BarkPattern = std::function<void(BarkSample& sample, double u, double v)>;

// Some species can wear the bark of another, or share it with a relative. Its pattern then goes by the name of that
// one. The type can change as well.
Recipe barkSettings(const Recipe& recipe);

class BarkField {
 public:
  // The amount of scars goes from 0 to 1. `noise` has to live as long as the field, `settings` need not: they
  // are what comes out of `barkSettings`.
  BarkField(std::string_view type, const Noise& noise, double scars, const Recipe& settings);

  // The sample is written over by the next call.
  const BarkSample& operator()(double u, double v);
  // The painter already has the four layers of noise for a whole row.
  const BarkSample& sample(double u, double v, double drift, double grain, double chip, double grit);

  // Whether a pattern cuts this bark. If not, only its pictures show what it is like.
  bool isCut() const { return bool(pattern_); }

 private:
  struct Socket {
    double x, y, size, slant, stretch;
  };
  void addSockets(double amount);
  void healSocket(double u, double v);

  const Noise* noise_;
  BarkPattern pattern_;
  BarkSample sample_;
  std::array<Socket, 12> sockets_{};
  bool has_sockets_ = false, is_aspen_ = false, is_gum_ = false;
  double lean_ = 0;
  int face_columns_ = 0, face_rows_ = 0;
};

}  // namespace treegen
