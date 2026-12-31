// SPDX-License-Identifier: MIT OR Apache-2.0
// When a thread of the caller's may go back to it.
#pragma once
#include <chrono>
#include <condition_variable>
#include <cstdint>
#include <mutex>

// Some hosts can't have a second thread of Python at work while they work themselves, see cloth_gate in physika_cloth.h.
// Whoever is `in` is with the caller, or on the way there; nobody comes in while it is shut.
struct Gate {
  std::mutex m;
  std::condition_variable c;
  int in = 0, waiting = 0;
  int64_t turn = 0; // how often it was opened
  bool shut = false;
  static inline thread_local bool ours = false;

  void leave() { in--, c.notify_all(); }
  // open() counts those that wait as in: who shuts it right behind them still waits for them.
  void come(std::unique_lock<std::mutex> &l) {
    if (!shut) {
      in++;
      return;
    }
    waiting++;
    c.wait(l, [&, was = turn] { return turn != was; });
  }
};
inline Gate gate;

// Long work goes on outside, whatever the gate does.
struct Outside {
  Outside() {
    if (Gate::ours) {
      std::lock_guard l(gate.m);
      gate.leave();
    }
  }
  ~Outside() {
    if (Gate::ours) {
      std::unique_lock l(gate.m);
      gate.come(l);
    }
  }
};
