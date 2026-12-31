// SPDX-License-Identifier: MIT OR Apache-2.0
// The threads that share out a solver's loops. It has them for itself: nothing is started when the library is loaded, nothing is
// left when the solver is gone, and no other OpenMP in the same program gets in the way. What a loop gives never depends on
// how many threads there are or on which of them did what.
#pragma once
#include <algorithm>
#include <atomic>
#include <cstdint>
#include <exception>
#include <thread>
#include <vector>
#ifdef __linux__
#include <sched.h>
#endif
#if defined(__x86_64__) || defined(_M_X64)
#include <immintrin.h>
#endif

namespace cloth {
class Team {
public:
  // As many as there are to be had: the caller alone does it, too.
  explicit Team(int threads) {
    try {
      others.reserve(std::max(0, threads - 1));
      for (int i = 1; i < threads; i++)
        others.emplace_back([this] { serve(); });
    } catch (...) {
    }
  }
  ~Team() {
    state = over, state.notify_all();
    for (auto &t : others)
      t.join();
  }
  int size() const { return int(others.size()) + 1; }

  // f(a, b) for pieces of 0 to n. The caller works too. Threads that are late, asleep or busy elsewhere are not waited for.
  template <class F> void run(int64_t n, int64_t piece, F &f) {
    job = [](void *q, int64_t a, int64_t b) { (*static_cast<F *>(q))(a, b); };
    what = &f, end = n, step = piece, next = 0, bad = nullptr, failed = false;
    state = ((state >> 32) + 1) << 32 | open; // nobody is in it: see below
    state.notify_all();
    take();
    state.fetch_and(~open);
    for (int k = 0; state & inside; k++)
      k < 4000 ? rest() : std::this_thread::yield();
    if (bad)
      std::rethrow_exception(bad);
  }

  // The team of this thread while it lives. None in the loops themselves: a loop in a loop is done by who meets it.
  static inline thread_local Team *here = nullptr;
  struct Use {
    Team *was = here;
    explicit Use(Team *t) { here = t; }
    ~Use() { here = was; }
  };

  static int processors() { // those that this program may use
#ifdef __linux__
    cpu_set_t set;
    if (!sched_getaffinity(0, sizeof set, &set))
      return CPU_COUNT(&set);
#endif
    return std::max(1u, std::thread::hardware_concurrency());
  }

private:
  // Which loop it is in the upper half, whether one may still come in, and how many of the others are in it.
  static constexpr uint64_t over = 1 << 17, open = 1 << 16, inside = open - 1;
  alignas(64) std::atomic<uint64_t> state{0};
  alignas(64) std::atomic<int64_t> next{0};
  alignas(64) void (*job)(void *, int64_t, int64_t) = nullptr;
  void *what = nullptr;
  int64_t end = 0, step = 1;
  std::exception_ptr bad;
  std::atomic<bool> failed{false};
  std::vector<std::thread> others;

  static void rest() {
#if defined(__x86_64__) || defined(_M_X64)
    _mm_pause();
#elif defined(__aarch64__) && !defined(_MSC_VER)
    asm volatile("isb");
#endif
  }
  void take() {
    Use none(nullptr);
    for (int64_t a; !failed && (a = next.fetch_add(step)) < end;)
      try {
        job(what, a, std::min(end, a + step));
      } catch (...) {
        if (!failed.exchange(true))
          bad = std::current_exception();
      }
  }
  void serve() {
    uint64_t done = 0; // the last loop that it was in
    for (int idle = 0;;) {
      uint64_t s = state;
      if (s & over)
        return;
      if (s & open && s >> 32 != done) {
        if (!state.compare_exchange_weak(s, s + 1))
          continue;
        done = s >> 32, take(), state.fetch_sub(1), idle = 0;
      } else if (idle++ < 4000) // the next loop mostly comes at once
        rest();
      else
        state.wait(s), idle = 0;
    }
  }
};

// f(i) for every i below n, dealt out in pieces.
template <class F> void deal(int64_t n, int64_t piece, F f) {
  auto part = [&f](int64_t a, int64_t b) {
    for (int64_t i = a; i < b; i++)
      f(i);
  };
  if (Team *t = Team::here; t && t->size() > 1 && n > piece)
    t->run(n, piece, part);
  else
    part(0, n);
}
} // namespace cloth
