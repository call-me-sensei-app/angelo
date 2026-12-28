// Spreads the rows of a picture over all cores using a lightweight persistent worker pool.
// Angelo modification: avoids per-call OS thread creation overhead of std::async across macOS/Windows/Linux
// while keeping bit-exact deterministic outputs, ABA/UAF-free synchronization, Windows DllMain safety, and
// re-entrant safety.
#pragma once
#include <algorithm>
#include <atomic>
#include <condition_variable>
#include <cstdint>
#include <exception>
#include <functional>
#include <mutex>
#include <thread>
#include <vector>

namespace treegen {

// How many threads a single plant may use. Zero means as many as there are cores.
inline std::atomic<unsigned> threads_per_plant = 0;

inline int threadsPerPlant() {
  const unsigned chosen = threads_per_plant.load(std::memory_order_relaxed);
  return int(chosen ? chosen : std::max(1u, std::thread::hardware_concurrency()));
}

namespace detail {

inline thread_local bool g_in_band_worker = false;

class BandPool {
 public:
  static BandPool& instance() {
#ifdef _WIN32
    // Intentional process-lifetime singleton on Windows: joining std::thread inside
    // DllMain(DLL_PROCESS_DETACH) deadlocks against the OS loader lock.
    static BandPool* pool = new BandPool();
    return *pool;
#else
    static BandPool pool;
    return pool;
#endif
  }

  void run(int bands, const std::function<void(int)>& fn) {
    if (bands <= 1 || g_in_band_worker) {
      for (int b = 0; b < bands; ++b) fn(b);
      return;
    }
    std::unique_lock<std::mutex> call_lock(call_mutex_, std::try_to_lock);
    if (!call_lock.owns_lock()) {
      // Another outer thread is using the shared pool; fall back cleanly without blocking or deadlocking.
      for (int b = 0; b < bands; ++b) fn(b);
      return;
    }
    const int needed_workers = std::min(bands - 1, max_workers_);
    ensureWorkers(needed_workers);

    {
      std::lock_guard<std::mutex> lk(mutex_);
      fn_ = &fn;
      total_bands_ = bands;
      next_band_.store(1, std::memory_order_relaxed);
      remaining_.store(bands - 1, std::memory_order_relaxed);
      first_exception_ = nullptr;
      ++generation_;
    }
    cv_work_.notify_all();

    // Calling thread executes band 0 and steals remaining work to eliminate tail latency.
    try {
      fn(0);
    } catch (...) {
      captureException(std::current_exception());
    }
    while (true) {
      const int idx = next_band_.fetch_add(1, std::memory_order_relaxed);
      if (idx >= bands) break;
      try {
        fn(idx);
      } catch (...) {
        captureException(std::current_exception());
      }
      if (remaining_.fetch_sub(1, std::memory_order_acq_rel) == 1) {
        std::lock_guard<std::mutex> lk(mutex_);
        cv_done_.notify_one();
      }
    }

    // Drain all work AND wait for every worker that claimed this generation to leave the loop
    // before clearing/destroying `fn` on the caller stack (prevents ABA / use-after-free).
    {
      std::unique_lock<std::mutex> lk(mutex_);
      cv_done_.wait(lk, [&] { return remaining_.load(std::memory_order_acquire) == 0; });
      fn_ = nullptr;
      cv_done_.wait(lk, [&] { return active_workers_ == 0; });
    }
    if (first_exception_) {
      std::exception_ptr ep = first_exception_;
      first_exception_ = nullptr;
      std::rethrow_exception(ep);
    }
  }

 private:
  BandPool() : max_workers_(int(std::max(1u, std::thread::hardware_concurrency())) - 1) {}

  ~BandPool() {
    {
      std::lock_guard<std::mutex> lk(mutex_);
      stop_ = true;
      fn_ = nullptr;
      ++generation_;
    }
    cv_work_.notify_all();
    for (auto& t : workers_) {
      if (t.joinable()) t.join();
    }
  }

  void ensureWorkers(int count) {
    if (int(workers_.size()) >= count) return;
    while (int(workers_.size()) < count) {
      workers_.emplace_back([this] { workerLoop(); });
    }
  }

  void captureException(std::exception_ptr ep) {
    std::lock_guard<std::mutex> lk(exc_mutex_);
    if (!first_exception_) first_exception_ = ep;
  }

  void workerLoop() {
    g_in_band_worker = true;
    uint64_t seen_gen = 0;
    while (true) {
      const std::function<void(int)>* task = nullptr;
      int total = 0;
      {
        std::unique_lock<std::mutex> lk(mutex_);
        cv_work_.wait(lk, [&] { return stop_ || (generation_ != seen_gen && fn_ != nullptr); });
        if (stop_) return;
        seen_gen = generation_;
        task = fn_;
        total = total_bands_;
        ++active_workers_;
      }
      while (true) {
        const int idx = next_band_.fetch_add(1, std::memory_order_relaxed);
        if (idx >= total) break;
        try {
          (*task)(idx);
        } catch (...) {
          captureException(std::current_exception());
        }
        if (remaining_.fetch_sub(1, std::memory_order_acq_rel) == 1) {
          std::lock_guard<std::mutex> lk(mutex_);
          cv_done_.notify_one();
        }
      }
      {
        std::lock_guard<std::mutex> lk(mutex_);
        --active_workers_;
        if (active_workers_ == 0 && remaining_.load(std::memory_order_acquire) == 0) {
          cv_done_.notify_one();
        }
      }
    }
  }

  int max_workers_ = 0;
  std::mutex call_mutex_;
  std::mutex mutex_;
  std::mutex exc_mutex_;
  std::condition_variable cv_work_;
  std::condition_variable cv_done_;
  std::vector<std::thread> workers_;
  const std::function<void(int)>* fn_ = nullptr;
  int total_bands_ = 0;
  int active_workers_ = 0;
  uint64_t generation_ = 0;
  bool stop_ = false;
  std::atomic<int> next_band_{0};
  std::atomic<int> remaining_{0};
  std::exception_ptr first_exception_;
};

}  // namespace detail

// Calls work(from, to) for bands of rows that together make up those from `first` to `last`. Every band runs on a
// worker of its own, so what it changes has to be its own too. Small pictures stay on this thread.
template <typename Work>
void inBands(int first, int last, const Work& work) {
  const int rows = last - first;
  if (rows <= 0) return;
  const int bands = std::clamp(rows / 64, 1, threadsPerPlant());
  if (bands <= 1) {
    work(first, last);
    return;
  }
  const auto start = [&](int band) { return first + int(int64_t(rows) * band / bands); };
  detail::BandPool::instance().run(bands, [&](int band) { work(start(band), start(band + 1)); });
}

}  // namespace treegen
