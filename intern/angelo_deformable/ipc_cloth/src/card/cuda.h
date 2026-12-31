// SPDX-License-Identifier: MIT OR Apache-2.0
// The few calls of the CUDA driver that are needed, found at run time: a machine without a card runs the rest all the same.
#pragma once
#include <algorithm>
#include <chrono>
#include <cmath>
#include <condition_variable>
#include <functional>
#include <map>
#include <memory>
#include <mutex>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>
#ifdef _WIN32
// The two that are needed: windows.h would make macros of near, far, min and max.
extern "C" __declspec(dllimport) struct HINSTANCE__ *__stdcall LoadLibraryA(const char *);
extern "C" __declspec(dllimport) long long(__stdcall *__stdcall GetProcAddress(struct HINSTANCE__ *, const char *))();
#else
#include <dlfcn.h>
#endif

struct CardKernels {
  const char *text; // PTX, from which the driver makes the code for any card, within half a minute, and keeps it until it is updated
  int registers;    // that a thread may use
  struct Ready {
    int kind; // compute capability, 10 major + minor
    const void *code;
  } ready[8]; // made when the library was built, for the usual cards. The last has kind 0
};
extern const CardKernels cloth_kernels, hair_kernels; // made by ptx.cpp
extern const int cloth_cuda;        // the CUDA that a driver must know to read it: 1000 major + 10 minor, by the compiler that wrote it

namespace card {
using Ptr = unsigned long long;

struct Driver {
  int (*version)(int *);
  int (*init)(unsigned);
  int (*deviceCount)(int *);
  int (*device)(int *, int);
  int (*deviceName)(char *, int, int);
  int (*deviceTells)(int *, int, int);
  int (*open)(void **, unsigned, int);
  int (*close)(void *);
  int (*push)(void *);
  int (*pop)(void **);
  int (*load)(void **, const void *, unsigned, int *, void **);
  int (*function)(void **, void *, const char *);
  int (*functionTells)(int *, int, void *);
  int (*global)(Ptr *, size_t *, void *, const char *);
  int (*stream)(void **, unsigned);
  int (*wait)(void *);
  int (*room)(Ptr *, size_t);
  int (*left)(size_t *, size_t *);
  int (*free)(Ptr);
  int (*clear)(Ptr, unsigned char, size_t);
  int (*zero)(Ptr, unsigned, size_t, void *);
  int (*up)(Ptr, const void *, size_t, void *);
  int (*down)(void *, Ptr, size_t, void *);
  int (*launch)(void *, unsigned, unsigned, unsigned, unsigned, unsigned, unsigned, unsigned, void *, void **, void **);
  int (*errorName)(int, const char **);

  // NVIDIA's own name for the driver that is there, 517.88, or nothing.
  static std::string number() {
    int (*init)(), (*tells)(char *, unsigned), (*end)();
#ifdef _WIN32
    auto lib = LoadLibraryA("nvml.dll");
    auto at = [&](const char *name) { return (void *)GetProcAddress(lib, name); };
#else
    auto lib = dlopen("libnvidia-ml.so.1", RTLD_NOW);
    auto at = [&](const char *name) { return dlsym(lib, name); };
#endif
    char text[96]{};
    if (lib) {
      init = reinterpret_cast<decltype(init)>(at("nvmlInit_v2")), end = reinterpret_cast<decltype(end)>(at("nvmlShutdown"));
      tells = reinterpret_cast<decltype(tells)>(at("nvmlSystemGetDriverVersion"));
      if (init && tells && end && init() == 0)
        tells(text, sizeof text - 1), end();
    }
    return text;
  }
  std::string lacks; // what the user can do about a driver that doesn't work, in words
  static const Driver &any() {
    static Driver d;
    static const bool there = d.works = d.find();
    return (void)there, d;
  }
  static const Driver *get() { return any().works ? &any() : nullptr; } // null: no driver, or none that works

private:
  bool works = false;
  bool find() {
#ifdef _WIN32
    auto lib = LoadLibraryA("nvcuda.dll");
    auto at = [&](const char *name) { return (void *)GetProcAddress(lib, name); };
#else
    auto lib = dlopen("libcuda.so.1", RTLD_NOW);
    auto at = [&](const char *name) { return dlsym(lib, name); };
#endif
    if (!lib)
      return false;
    bool all = true;
    auto set = [&](auto &f, const char *name) { f = reinterpret_cast<std::decay_t<decltype(f)>>(at(name)), all &= f != nullptr; };
    set(version, "cuDriverGetVersion"), set(init, "cuInit"), set(deviceCount, "cuDeviceGetCount"), set(device, "cuDeviceGet"), set(deviceName, "cuDeviceGetName");
    set(deviceTells, "cuDeviceGetAttribute"), set(open, "cuCtxCreate_v2"), set(close, "cuCtxDestroy_v2");
    set(push, "cuCtxPushCurrent_v2"), set(pop, "cuCtxPopCurrent_v2"), set(load, "cuModuleLoadDataEx");
    set(function, "cuModuleGetFunction"), set(functionTells, "cuFuncGetAttribute"), set(global, "cuModuleGetGlobal_v2");
    set(stream, "cuStreamCreate"), set(wait, "cuStreamSynchronize"), set(room, "cuMemAlloc_v2"), set(left, "cuMemGetInfo_v2"), set(free, "cuMemFree_v2");
    set(clear, "cuMemsetD8_v2"), set(zero, "cuMemsetD32Async"), set(up, "cuMemcpyHtoDAsync_v2"), set(down, "cuMemcpyDtoHAsync_v2");
    set(launch, "cuLaunchKernel"), set(errorName, "cuGetErrorName");
    int knows = 0;
    if (!all || version(&knows) || knows < cloth_cuda) {
      // The first drivers with that CUDA, by NVIDIA's release notes.
      static const std::map<int, const char *> first = {{11080, "version 520"}, {12020, "version 537"}, {12040, "version 552"}, {12090, "version 576"}};
      auto f = first.find(cloth_cuda);
      auto is = number();
      lacks = "the NVIDIA driver " + (is.empty() ? is : is + " ") + "is too old. Install " +
              (f != first.end() ? f->second : "one for CUDA " + std::to_string(cloth_cuda / 1000) + "." + std::to_string(cloth_cuda % 1000 / 10)) +
              " or later from nvidia.com/drivers";
      return false;
    }
    int e = init(0);
    if (e && e != 100 /* no card */) {
      const char *name = nullptr;
      errorName(e, &name);
      lacks = std::string("the NVIDIA driver doesn't start (") + (name ? name : std::to_string(e).c_str()) + "). Install it again from nvidia.com/drivers and restart the computer";
    }
    return e == 0;
  }
};

// The cards that the kernels run on, by their number: Turing (compute capability 7.5) and later.
inline std::vector<std::pair<int, std::string>> cards() {
  std::vector<std::pair<int, std::string>> all;
  int count = 0;
  auto d = Driver::get();
  if (d && d->deviceCount(&count) == 0)
    for (int i = 0; i < count; i++) {
      int dev, major = 0, minor = 0;
      char name[128]{};
      if (d->device(&dev, i) == 0 && d->deviceTells(&major, 75, dev) == 0 && d->deviceTells(&minor, 76, dev) == 0 &&
          10 * major + minor >= 75 && d->deviceName(name, sizeof name - 1, dev) == 0)
        all.push_back({i, name});
    }
  return all;
}

// Why there is none of them though there is something from NVIDIA, in words, or nothing.
inline std::string trouble() {
  auto d = Driver::get();
  int count = 0, dev;
  char name[128]{};
  if (!d)
    return Driver::any().lacks;
  if (!cards().empty() || d->deviceCount(&count) || !count || d->device(&dev, 0) || d->deviceName(name, sizeof name - 1, dev))
    return "";
  return std::string(name) + " is too old";
}

// The driver at work on PTX. It can't be interrupted, so it has a thread of its own: whoever waits for it can leave, and who
// comes next waits for the same one.
struct Making {
  const char *text;
  int number;
  void *context = nullptr, *module = nullptr;
  int error = 0;
  char log[4096]{};
  bool done = false, left = false; // left: nobody waits for it
  std::thread work;
  const std::chrono::steady_clock::time_point began = std::chrono::steady_clock::now();

  static std::shared_ptr<Making> of(const CardKernels &kernels, int number, const std::function<void()> &look) {
    auto &a = all();
    std::unique_lock l(a.m);
    std::shared_ptr<Making> k;
    for (auto &one : a.on)
      if (one->left && !one->done && one->text == kernels.text && one->number == number)
        k = one, k->left = false;
    if (!k) {
      k = std::make_shared<Making>();
      k->text = kernels.text, k->number = number;
      a.on.push_back(k);
      try {
        k->work = std::thread([k = k.get(), registers = size_t(kernels.registers), &a] {
          k->make(registers);
          std::lock_guard l(a.m);
          if (k->left)
            k->drop();
          k->done = true, a.c.notify_all(); // the last it does
        });
      } catch (...) {
        a.on.pop_back();
        throw;
      }
    }
    while (!k->done) {
      a.c.wait_for(l, std::chrono::milliseconds(50));
      if (k->done || !look)
        continue;
      l.unlock();
      try {
        look();
      } catch (...) {
        l.lock();
        k->left = true;
        if (k->done)
          k->drop();
        throw;
      }
      l.lock();
    }
    std::erase(a.on, k), l.unlock();
    k->work.join();
    return k;
  }
  static bool waited() { // whether somebody waits for one now. What it has kept from last time is there within a second
    std::lock_guard l(all().m);
    return std::any_of(all().on.begin(), all().on.end(), [](auto &k) { return !k->done && !k->left && std::chrono::steady_clock::now() - k->began > std::chrono::seconds(1); });
  }
  // When the program ends the driver must not be taken down under them. Its own compiler is loaded late and goes first of all, so
  // that nothing which runs by itself at the end comes early enough.
  static void rest() {
    std::unique_lock l(all().m);
    all().c.wait(l, [] { return std::all_of(all().on.begin(), all().on.end(), [](auto &k) { return k->done; }); });
    std::erase_if(all().on, [](auto &k) { return k->left && (k->work.join(), true); }); // others have somebody who does it
  }

private:
  struct All {
    std::mutex m;
    std::condition_variable c;
    std::vector<std::shared_ptr<Making>> on;
  };
  static All &all() {
    static All &a = *new All; // for the threads, whatever ends first
    return a;
  }
  void make(size_t registers) {
    auto d = Driver::get();
    int option[] = {0 /* registers */, 5 /* errors */, 6 /* room for them */};
    void *value[] = {(void *)registers, log, (void *)sizeof log}, *was;
    if ((error = d->open(&context, 4 /* a waiting thread sleeps */, number)))
      return;
    error = d->load(&module, text, 3, option, value);
    d->pop(&was);
  }
  void drop() { // what it made lies in the driver's own store for the next one
    if (context)
      Driver::get()->close(context), context = nullptr;
  }
};

// One card with a context of its own, so that other users of it in this process are left alone.
struct Card {
  const Driver *cuda = nullptr; // set once it is ready
  void *context = nullptr, *module = nullptr, *stream = nullptr;
  std::map<std::string, void *> kernel;
  int number = 0;

  Card() = default;
  Card(const Card &) = delete;
  ~Card() {
    if (context)
      Driver::get()->close(context); // with all that lies in it
  }

  // While one of these lives the calling thread works with this card.
  struct Turn {
    const Driver *d = nullptr;
    Turn(Card &c) {
      if (c.context)
        c.ok(Driver::get()->push(c.context), "the card is gone"), d = Driver::get();
    }
    Turn(const Turn &) = delete;
    ~Turn() {
      void *was;
      if (d)
        d->pop(&was);
    }
  };

  void ok(int e, const char *what) const {
    if (!e)
      return;
    const char *name = nullptr;
    Driver::get()->errorName(e, &name);
    throw std::runtime_error(std::string(what) + ": " + (name ? name : "CUDA error " + std::to_string(e)));
  }
  // look is asked several times a second if that takes long, and may throw to end it.
  void start(int which, const std::function<void()> &look, const CardKernels &kernels = cloth_kernels) {
    auto d = Driver::get();
    if (!d)
      throw std::runtime_error("no CUDA driver");
    ok(d->device(&number, which), "no such card");
    if (const void *code = ready(kernels)) {
      void *was;
      ok(d->open(&context, 4 /* a waiting thread sleeps */, number), "the card can't be used");
      int e = d->load(&module, code, 0, nullptr, nullptr);
      d->pop(&was);
      if (e == 2 /* no memory */)
        ok(e, "the driver can't take the kernels");
      if (e) // a driver that doesn't know this code, though it knows the card
        d->close(context), context = module = nullptr;
    }
    if (!module) {
      auto made = Making::of(kernels, number, look);
      context = made->context, module = made->module;
      ok(made->error, module || !context ? "the card can't be used" : (std::string("the driver can't take the kernels: ") + made->log).c_str());
    }
    Turn turn(*this);
    ok(d->stream(&stream, 0), "stream");
    cuda = d;
  }
  // Code runs on cards of its major number that are no older.
  const void *ready(const CardKernels &kernels) const {
    int major = 0, minor = 0, best = 0;
    ok(Driver::get()->deviceTells(&major, 75, number), "which card"), ok(Driver::get()->deviceTells(&minor, 76, number), "which card");
    const void *code = nullptr;
    for (auto r = kernels.ready; r->kind; r++)
      if (r->kind / 10 == major && r->kind % 10 <= minor && r->kind > best)
        best = r->kind, code = r->code;
    return code;
  }
  void *function(const char *name) {
    auto &f = kernel[name];
    if (!f)
      ok(cuda->function(&f, module, name), name);
    return f;
  }
  template <class... A> void launch(const char *name, int blocks, int lanes, A... a) {
    void *arg[] = {(void *)&a..., nullptr};
    ok(cuda->launch(function(name), blocks, 1, 1, lanes, 1, 1, 0, stream, arg, nullptr), name);
  }
  // One thread an item, in blocks of 256.
  template <class... A> void run(const char *name, int items, A... a) {
    if (items > 0)
      launch(name, (items + 255) / 256, 256, a...);
  }
  // How many blocks of 256 threads of a kernel that keeps them all to its end are best for so many points. Each processor
  // of the card has room for a few at a time, but where they wait for each other more of them wait longer. Measured on an L4
  // with 1 to 4 a processor: 2,000 points want 1, 12,000 2, 40,000 3, 120,000 4.
  int abreast(const char *name, int points) {
    int cores = 0, most = 0;
    ok(cuda->deviceTells(&cores, 16, number), "cores"), ok(cuda->functionTells(&most, 0, function(name)), name);
    return cores * std::max(1, std::min(most / 256, int(std::ceil(4 * std::cbrt(points / 150000.)))));
  }
  Ptr room(size_t bytes) {
    Ptr p = 0;
    bytes = std::max<size_t>(bytes, 16);
    ok(cuda->room(&p, bytes), "not enough memory on the card"), ok(cuda->clear(p, 0, bytes), "memory");
    return p;
  }
  void free(Ptr p) {
    if (p)
      ok(cuda->free(p), "free");
  }
  size_t spare() { // bytes that can still be had, less some for the screen and others
    size_t left = 0, all = 0;
    ok(cuda->left(&left, &all), "memory");
    return left - std::min(left, all / 16);
  }
  void wait() { ok(cuda->wait(stream), "the card failed"); }
  void up(Ptr to, const void *from, size_t bytes) {
    if (bytes)
      ok(cuda->up(to, from, bytes, stream), "upload");
  }
  void down(void *to, Ptr from, size_t bytes) {
    if (bytes)
      ok(cuda->down(to, from, bytes, stream), "download"), wait();
  }
  void zero(Ptr p, size_t words) { ok(cuda->zero(p, 0, words, stream), "clear"); }
  void constant(const void *from, size_t bytes) {
    Ptr p = 0;
    size_t size = 0;
    ok(cuda->global(&p, &size, module, "g"), "constants");
    if (size != bytes)
      throw std::runtime_error("host and card disagree on their layout");
    up(p, from, bytes), wait();
  }
};
} // namespace card
