// SPDX-License-Identifier: MIT OR Apache-2.0
// The graphics of an Apple computer, behind the same calls as cuda.h. Host and card see the same memory here.
#pragma once
#include <algorithm>
#include <climits>
#include <deque>
#include <functional>
#include <initializer_list>
#include <map>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>

namespace card {
using Ptr = unsigned long long; // where it lies for the card

std::vector<std::pair<int, std::string>> cards();

struct Ended : std::runtime_error { // the system ended work that was under way, say because the screen had to wait for it
  using runtime_error::runtime_error;
};

struct Word { // an argument of a kernel, see metal.h
  unsigned bits, kind;
  int more = 0;
  Word(int v) : bits(unsigned(v)), kind(1) {}
  Word(float v);
  Word(unsigned read, int more) : bits(read), kind(2), more(more) {} // a counter that the card has read by then
};

struct Card {
  struct Inside;
  std::unique_ptr<Inside> in;
  struct Turn {
    Turn(Card &) {}
  };
  Card();
  Card(const Card &) = delete;
  ~Card();
  void start(int which, const std::function<void()> &look);
  Ptr room(size_t bytes);
  void free(Ptr p);
  size_t spare() const; // bytes that can still be had
  void *at(Ptr p) const; // the same place for the host. What the card writes there holds after wait
  // Kernels go one after the other, in groups of 256 threads. They are collected until somebody waits.
  void launch(const char *name, int groups, const Word *a, size_t count);
  void launch(const char *name, int groups, std::initializer_list<Word> a) { launch(name, groups, a.begin(), a.size()); }
  template <class... A> void run(const char *name, int items, A... a) {
    if (items > 0)
      launch(name, (items + 255) / 256, {Word(a)...});
  }
  void clear(Ptr p, size_t words, Ptr halt); // in its turn among the kernels
  void beside() { together = true; }         // the next launch does not wait for the one before it
  int collected() const;                     // how many wait to be sent
  long send();                               // they may begin. A number for wait
  void wait(long until = -1);
  int piece = 16; // launches that are sent together, at most twice as many
  void again();   // after Ended: goes on with what lies there, from now on in the smallest pieces
  bool together = false, cleared = false;
  void up(Ptr to, const void *from, size_t bytes);
  void down(void *to, Ptr from, size_t bytes);
  void zero(Ptr p, size_t words);
  void constant(const void *from, size_t bytes);
};
} // namespace card
