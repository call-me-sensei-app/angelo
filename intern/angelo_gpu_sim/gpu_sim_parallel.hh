/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later */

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

namespace angelo_gpu_sim {

/* Lightweight persistent worker thread pool avoiding OS thread create/join per call.
 * Keeps stack footprint bounded and caps worker count to physical/logical concurrency. */
class ThreadPool {
 public:
  static ThreadPool &instance()
  {
    /* Intentional immortal singleton: avoids joining worker threads inside
     * Windows DllMain(DLL_PROCESS_DETACH) under the OS loader lock. */
    static ThreadPool *pool = new ThreadPool();
    return *pool;
  }

  int32_t num_threads() const
  {
    return num_threads_;
  }

  template<typename Fn>
  void parallel_for(int32_t count, Fn &&fn, int32_t grain = 64)
  {
    if (count <= 0) {
      return;
    }
    const int32_t g = std::max<int32_t>(1, grain);
    if (num_threads_ <= 1 || count <= g) {
      fn(0, count);
      return;
    }
    /* Prevent re-entrant deadlock if a worker calls parallel_for nested. */
    if (is_worker_thread()) {
      fn(0, count);
      return;
    }

    std::unique_lock<std::mutex> run_lock(run_mtx_);
    const int32_t max_tasks = std::min<int32_t>(num_threads_, (count + g - 1) / g);
    if (max_tasks <= 1) {
      fn(0, count);
      return;
    }

    std::atomic<int32_t> next_idx{0};
    std::atomic<bool> cancelled{false};
    std::exception_ptr first_exc = nullptr;
    std::mutex exc_mtx;
    const int32_t chunk = std::max<int32_t>(g, (count + max_tasks * 4 - 1) / (max_tasks * 4));
    std::function<void()> body = [&]() {
      try {
        while (!cancelled.load(std::memory_order_relaxed)) {
          const int32_t start = next_idx.fetch_add(chunk, std::memory_order_relaxed);
          if (start >= count) {
            break;
          }
          const int32_t end = std::min<int32_t>(count, start + chunk);
          fn(start, end);
        }
      }
      catch (...) {
        cancelled.store(true, std::memory_order_relaxed);
        std::lock_guard<std::mutex> elk(exc_mtx);
        if (!first_exc) {
          first_exc = std::current_exception();
        }
      }
    };

    {
      std::lock_guard<std::mutex> lk(mtx_);
      active_fn_ = &body;
      pending_workers_ = max_tasks - 1;
      dispatch_workers_ = max_tasks - 1;
      ++generation_;
    }
    cv_work_.notify_all();

    /* Calling thread participates directly (zero wasted wait) and always drains workers before unwind. */
    body();

    {
      std::unique_lock<std::mutex> lk(mtx_);
      cv_done_.wait(lk, [&]() { return pending_workers_ == 0; });
      active_fn_ = nullptr;
    }
    if (first_exc) {
      std::rethrow_exception(first_exc);
    }
  }

 private:
  ThreadPool()
  {
    const unsigned hc = std::thread::hardware_concurrency();
    num_threads_ = int32_t(std::clamp<unsigned>(hc == 0 ? 1u : hc, 1u, 32u));
    workers_.reserve(size_t(std::max(0, num_threads_ - 1)));
    try {
      for (int32_t i = 1; i < num_threads_; ++i) {
        workers_.emplace_back([this]() { worker_loop(); });
      }
    }
    catch (...) {
      shutdown_workers();
      num_threads_ = 1;
    }
  }

  void shutdown_workers() noexcept
  {
    {
      std::lock_guard<std::mutex> lk(mtx_);
      stop_ = true;
      ++generation_;
    }
    cv_work_.notify_all();
    for (auto &t : workers_) {
      if (t.joinable()) {
        t.join();
      }
    }
    workers_.clear();
  }

  ~ThreadPool()
  {
    shutdown_workers();
  }

  static bool &is_worker_thread()
  {
    thread_local bool flag = false;
    return flag;
  }

  void worker_loop()
  {
    is_worker_thread() = true;
    uint64_t seen_gen = 0;
    while (true) {
      std::function<void()> *job = nullptr;
      {
        std::unique_lock<std::mutex> lk(mtx_);
        cv_work_.wait(lk, [&]() { return stop_ || generation_ != seen_gen; });
        if (stop_) {
          return;
        }
        seen_gen = generation_;
        if (dispatch_workers_ > 0 && active_fn_ != nullptr) {
          --dispatch_workers_;
          job = active_fn_;
        }
      }
      if (job != nullptr) {
        (*job)();
        std::lock_guard<std::mutex> lk(mtx_);
        if (--pending_workers_ == 0) {
          cv_done_.notify_one();
        }
      }
    }
  }

  int32_t num_threads_ = 1;
  std::vector<std::thread> workers_;
  std::mutex run_mtx_;
  std::mutex mtx_;
  std::condition_variable cv_work_;
  std::condition_variable cv_done_;
  std::function<void()> *active_fn_ = nullptr;
  int32_t dispatch_workers_ = 0;
  int32_t pending_workers_ = 0;
  uint64_t generation_ = 0;
  bool stop_ = false;
};

template<typename Fn>
inline void parallel_for(int32_t count, Fn &&fn, int32_t grain = 64)
{
  ThreadPool::instance().parallel_for(count, std::forward<Fn>(fn), grain);
}

}  // namespace angelo_gpu_sim
