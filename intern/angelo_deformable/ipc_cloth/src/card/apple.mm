// SPDX-License-Identifier: MIT OR Apache-2.0
#include "apple.h"
#import <Metal/Metal.h>
#include <cstdio>
#include <cstring>
#include <deque>
#include <map>
#include <unordered_map>

extern const unsigned char cloth_metal_source[]; // kernels.metal bundled source
extern const unsigned long cloth_metal_source_size;

namespace card {
Word::Word(float v) : kind(0) { std::memcpy(&bits, &v, 4); }

static id<MTLDevice> theDevice() {
  static id<MTLDevice> d = [] {
    id<MTLDevice> d = nil;
    if (@available(macOS 13, *)) {
      d = MTLCreateSystemDefaultDevice();
      if (![d supportsFamily:MTLGPUFamilyApple7]) // M1 and later
        d = nil;
    }
    return d;
  }();
  return d;
}
std::vector<std::pair<int, std::string>> cards() {
  if (auto d = theDevice())
    return {{0, d.name.UTF8String}};
  return {};
}

struct Card::Inside {
  id<MTLDevice> device;
  id<MTLCommandQueue> queue;
  id<MTLLibrary> library;
  id<MTLBuffer> globals;
  id<MTLCommandBuffer> open;
  id<MTLFence> turn; // what lies in untracked room is kept in order between one buffer and the next by this alone
  std::deque<std::pair<long, id<MTLCommandBuffer>>> sent;
  long number = 0;
  int collected = 0;
  id<MTLComputeCommandEncoder> pass;
  std::unordered_map<const char *, id<MTLComputePipelineState>> known; // by the address of the name, which is a literal
  std::map<std::string, id<MTLComputePipelineState>> pipeline;
  std::map<Ptr, id<MTLBuffer>> room;
  size_t held = 0; // bytes in there
  std::vector<id<MTLResource>> all; // everything the card may reach, for each pass
  id set;                           // the same once for all, from macOS 15 on
  bool changed = false;
  id<MTLComputePipelineState> kernel(const char *name) {
    auto &p = known[name];
    if (p)
      return p;
    auto &q = pipeline[name];
    if (!q) {
      NSError *e = nil;
      auto f = [library newFunctionWithName:@(name)];
      if (!f)
        throw std::runtime_error(std::string("no kernel ") + name);
      q = [device newComputePipelineStateWithFunction:f error:&e];
      if (!q)
        throw std::runtime_error(std::string(name) + ": " + (e ? e.localizedDescription.UTF8String : "no pipeline"));
      if (q.threadExecutionWidth != 32 || q.maxTotalThreadsPerThreadgroup < 256)
        throw std::runtime_error(std::string("this card runs ") + name + " in groups that are too small");
    }
    return p = q;
  }
  void line() { // where the work queues up
    queue = [device newCommandQueue], turn = [device newFence];
    if (!queue || !turn)
      throw std::runtime_error("the card takes no work");
    if (@available(macOS 15, *))
      if (set)
        [queue addResidencySet:(id<MTLResidencySet>)set];
  }
  void begin() {
    if (pass)
      return;
    if (@available(macOS 15, *))
      if (changed && set)
        [(id<MTLResidencySet>)set commit], changed = false;
    open = [queue commandBufferWithUnretainedReferences];
    pass = [open computeCommandEncoderWithDispatchType:MTLDispatchTypeConcurrent];
    if (!pass)
      throw std::runtime_error("the card takes no work");
    if (!set) {
      if (changed) {
        all.clear(), changed = false;
        for (auto &[p, b] : room)
          all.push_back(b);
      }
      [pass useResources:all.data() count:all.size() usage:MTLResourceUsageRead | MTLResourceUsageWrite];
    }
    [pass waitForFence:turn];
    [pass setBuffer:globals offset:0 atIndex:0];
    [pass setThreadgroupMemoryLength:1024 atIndex:0];
  }
};
Card::Card() = default;
Card::~Card() {
  if (in && in->pass)
    [in->pass endEncoding];
  if (in)
    for (auto &[k, b] : in->sent)
      [b waitUntilCompleted];
}
void Card::start(int, const std::function<void()> &) {
  @autoreleasepool {
    auto a = std::make_unique<Inside>();
    a->device = theDevice();
    if (!a->device)
      throw std::runtime_error("no graphics that can do this");
    NSError *e = nil;
    static id<MTLLibrary> shared_lib = nil;
    static std::string shared_err;
    static dispatch_once_t once;
    id<MTLDevice> dev_for_once = a->device;
    dispatch_once(&once, ^{
      @autoreleasepool {
        MTLCompileOptions *opts = [MTLCompileOptions new];
        opts.languageVersion = MTLLanguageVersion3_0;
        if (@available(macOS 15, *)) {
          opts.mathMode = MTLMathModeSafe;
        } else {
#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wdeprecated-declarations"
          opts.fastMathEnabled = NO;
#pragma clang diagnostic pop
        }
        NSString *src = [[NSString alloc] initWithBytes:cloth_metal_source
                                                 length:(NSUInteger)cloth_metal_source_size
                                               encoding:NSUTF8StringEncoding];
        NSError *ce = nil;
        shared_lib = [dev_for_once newLibraryWithSource:src options:opts error:&ce];
        if (!shared_lib && ce) {
          shared_err = ce.localizedDescription.UTF8String;
        }
      }
    });
    a->library = shared_lib;
    if (!a->library)
      throw std::runtime_error(std::string("the card can't take the kernels: ") + shared_err);
    a->globals = [a->device newBufferWithLength:4096 options:MTLResourceStorageModeShared];
    if (!a->globals)
      throw std::runtime_error("not enough memory on the card");
    if (@available(macOS 15, *))
      a->set = [a->device newResidencySetWithDescriptor:[MTLResidencySetDescriptor new] error:&e];
    a->line();
    in = std::move(a);
  }
}
Ptr Card::room(size_t bytes) {
  bytes = std::max<size_t>(bytes, 16);
  // More than the card can work with at once is lent, too, but then the whole computer does nothing but swap.
  const size_t most = in->device.recommendedMaxWorkingSetSize;
  id<MTLBuffer> b = nil;
  if (in->held + bytes <= most)
    b = [in->device newBufferWithLength:bytes options:MTLResourceStorageModeShared | MTLResourceHazardTrackingModeUntracked];
  if (!b) {
    char text[160];
    std::snprintf(text, sizeof text, "not enough memory on the card: %.1f GB and %.1f GB more, of %.1f GB", in->held / 1e9, bytes / 1e9, most / 1e9);
    throw std::runtime_error(text);
  }
  std::memset(b.contents, 0, bytes);
  if (@available(macOS 15, *))
    if (in->set)
      [(id<MTLResidencySet>)in->set addAllocation:b];
  in->room[b.gpuAddress] = b, in->held += b.length, in->changed = true;
  return b.gpuAddress;
}
void Card::free(Ptr p) {
  auto k = in->room.find(p);
  if (k == in->room.end())
    return;
  wait();
  if (@available(macOS 15, *))
    if (in->set)
      [(id<MTLResidencySet>)in->set removeAllocation:k->second], [(id<MTLResidencySet>)in->set commit]; // or it is kept until the next launch
  in->held -= k->second.length, in->room.erase(k), in->all.clear(), in->changed = true;
}
size_t Card::spare() const {
  const size_t most = in->device.recommendedMaxWorkingSetSize, has = in->held;
  return most - std::min(most, has);
}
void *Card::at(Ptr p) const {
  auto k = in->room.upper_bound(p);
  if (k == in->room.begin())
    throw std::runtime_error("no such place on the card");
  --k;
  if (p - k->first > k->second.length)
    throw std::runtime_error("no such place on the card");
  return (char *)k->second.contents + (p - k->first);
}
void Card::launch(const char *name, int groups, const Word *a, size_t count) {
  if (groups <= 0) {
    together = false;
    return;
  }
  @autoreleasepool {
    auto p = in->kernel(name);
    in->begin();
    [in->pass setComputePipelineState:p];
    if (count)
      [in->pass setBytes:a length:count * sizeof(Word) atIndex:1];
    if (!together && in->collected)
      [in->pass memoryBarrierWithScope:MTLBarrierScopeBuffers];
    together = cleared = false, in->collected++;
    [in->pass dispatchThreadgroups:MTLSizeMake(groups, 1, 1) threadsPerThreadgroup:MTLSizeMake(256, 1, 1)];
  }
}
int Card::collected() const { return in->collected; }
void Card::clear(Ptr p, size_t words, Ptr halt) {
  if (!words) {
    together = false;
    return;
  }
  @autoreleasepool {
    auto k = in->kernel("fill");
    in->begin();
    Word n = int(words);
    Ptr to[] = {p, halt};
    [in->pass setComputePipelineState:k];
    [in->pass setBytes:to length:sizeof to atIndex:0];
    [in->pass setBytes:&n length:sizeof n atIndex:1];
    if (!cleared && in->collected)
      [in->pass memoryBarrierWithScope:MTLBarrierScopeBuffers];
    together = false, cleared = true, in->collected++;
    [in->pass dispatchThreadgroups:MTLSizeMake((words + 4095) / 4096, 1, 1) threadsPerThreadgroup:MTLSizeMake(256, 1, 1)];
    [in->pass setBuffer:in->globals offset:0 atIndex:0];
  }
}
long Card::send() {
  if (in->pass) {
    [in->pass updateFence:in->turn], [in->pass endEncoding], in->pass = nil;
    in->sent.push_back({++in->number, in->open}); // first: whatever is under way has to be known
    [in->open commit], in->open = nil, in->collected = 0;
  }
  return in->number;
}
void Card::wait(long until) {
  @autoreleasepool {
    if (until < 0)
      until = send();
    while (!in->sent.empty() && in->sent.front().first <= until) {
      auto b = in->sent.front().second;
      [b waitUntilCompleted];
      in->sent.pop_front();
      if (b.status != MTLCommandBufferStatusCompleted) {
        for (auto &[k, c] : in->sent)
          [c waitUntilCompleted];
        in->sent.clear();
        throw Ended(std::string("macOS ended the work on the card: ") + (b.error ? b.error.localizedDescription.UTF8String : "no reason given"));
      }
    }
  }
}
void Card::again() {
  if (in->pass)
    [in->pass endEncoding];
  in->pass = nil, in->open = nil, in->collected = 0, together = cleared = false;
  in->line(); // the old one may be shut for good
  piece = 1;
}
void Card::up(Ptr to, const void *from, size_t bytes) {
  if (bytes)
    wait(), std::memcpy(at(to), from, bytes);
}
void Card::down(void *to, Ptr from, size_t bytes) {
  if (bytes)
    wait(), std::memcpy(to, at(from), bytes);
}
void Card::zero(Ptr p, size_t words) { wait(), std::memset(at(p), 0, 4 * words); }
void Card::constant(const void *from, size_t bytes) {
  if (bytes > 4096)
    throw std::runtime_error("host and card disagree on their layout");
  wait(), std::memcpy(in->globals.contents, from, bytes);
}
} // namespace card
