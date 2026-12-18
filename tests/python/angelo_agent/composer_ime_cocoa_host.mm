/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Run the Cocoa text client without a Blender window, system Dictation or a microphone.
 * The host executable uses the default allocator and collects GHOST events until read. */
#include "MEM_guardedalloc.h"
#undef MEM_CXX_CLASS_ALLOC_FUNCS
#define MEM_CXX_CLASS_ALLOC_FUNCS(id)
#include "intern/GHOST_WindowCocoa.hh"
#import <Cocoa/Cocoa.h>
#include <algorithm>
#include <cassert>
#include <vector>

class GHOST_SystemCocoa {
 public:
  std::vector<std::unique_ptr<GHOST_EventIME>> events;
  bool wake = false;
  int keys = 0;
  void handleKeyEvent(NSEvent *)
  {
    ++keys;
  }
  void handleMouseEvent(NSEvent *) {}
  void handleWindowEvent(GHOST_TEventType, GHOST_WindowCocoa *) {}
  void dispatchEvents() {}
  uint64_t getMilliSeconds()
  {
    return 0;
  }
  void pushEvent(std::unique_ptr<GHOST_EventIME> e)
  {
    events.push_back(std::move(e));
  }
  GHOST_SystemCocoa *getEventManager()
  {
    return this;
  }
  void removeTypeEvents(GHOST_TEventType type, const GHOST_IWindow *window)
  {
    std::erase_if(events, [&](const auto &event) {
      return event->getWindow() == window && event->getType() == type;
    });
  }
  void notifyExternalEventProcessed()
  {
    wake = true;
  }
  std::vector<std::string> updates()
  {
    std::vector<std::string> result;
    for (const auto &e : events) {
      if (e->getType() == GHOST_kEventImeComposition) {
        auto &data = *static_cast<const GHOST_TEventImeData *>(e->getData());
        result.push_back(data.result + "|" + data.composite);
      }
    }
    events.clear();
    return result;
  }
};

#define COCOA_VIEW_CLASS DictationView
#define COCOA_VIEW_BASE_CLASS NSView
#include "intern/GHOST_WindowViewCocoa.hh"

/* Stand in for the keyboard layout and input method without changing system settings. */
@interface TestView : DictationView
@end
@implementation TestView
- (void)checkImeEnabled
{
  ime.state_flag &= ~GHOST_IME_ENABLED;
}
- (void)setImeCandidateWinPos:(int32_t)x y:(int32_t)y w:(int32_t)w h:(int32_t)h
{
  ime.candidate_window_position = NSMakeRect(x, y, w, h);
}
- (void)interpretKeyEvents:(NSArray<NSEvent *> *)events
{
  if (ime.state_flag & GHOST_IME_ENABLED) {
    [self insertText:@"가"];
    [self insertText:@"나"];
  }
  else {
    [self insertText:@"é"];
  }
}
- (void)simulateInterpretedKey:(BOOL)use_ime
{
  if (use_ime) {
    ime.state_flag |= GHOST_IME_ENABLED;
  }
  [self keyDown:[NSEvent keyEventWithType:NSEventTypeKeyDown
                                       location:NSZeroPoint
                                  modifierFlags:0
                                      timestamp:0
                                   windowNumber:0
                                        context:nil
                                     characters:@""
                    charactersIgnoringModifiers:@"e"
                                      isARepeat:NO
                                        keyCode:kVK_ANSI_E]];
  ime.state_flag &= ~GHOST_IME_ENABLED;
}
@end
int main()
{
  @autoreleasepool {
    GHOST_SystemCocoa sink;
    TestView *v = [[TestView alloc] initWithSystemCocoa:&sink
                                            windowCocoa:nullptr
                                                  frame:NSZeroRect];
    const auto none = NSMakeRange(NSNotFound, 0);
    [v insertText:@"no focus"];
    assert(sink.events.empty());
    [v beginIME:10 y:12 w:0 h:18 completed:true];
    assert(NSEqualRects(v.unionRectInVisibleSelectedRange, NSMakeRect(10, 12, 0, 18)));
    [v simulateInterpretedKey:NO];
    assert(sink.events.empty() && sink.keys == 1);
    [v setMarkedText:@"draft" selectedRange:none replacementRange:none];
    [v setMarkedText:@"second" selectedRange:NSMakeRange(2, 1) replacementRange:none];
    NSAttributedString *rich = [[NSAttributedString alloc] initWithString:@"café 🌊"];
    [v insertText:rich replacementRange:none];
    [rich release];
    [v insertText:@"東京"];
    assert(sink.wake && ![v hasMarkedText]);
    assert(sink.updates() == std::vector<std::string>({"|draft", "|second", "café 🌊|", "東京|"}));
    [v simulateInterpretedKey:YES];
    assert(sink.updates() == std::vector<std::string>({"가나|"}));
    [v setMarkedText:@"accept" selectedRange:none replacementRange:none];
    [v unmarkText];
    assert(sink.updates() == std::vector<std::string>({"|accept", "accept|"}));
    [v setMarkedText:@"cancel" selectedRange:none replacementRange:none];
    [v setMarkedText:@"" selectedRange:none replacementRange:none];
    assert(sink.updates() == std::vector<std::string>({"|cancel", "|"}));
    [v setImeSelection:NSMakeRange(5, 3)];
    assert(NSEqualRanges(v.selectedRange, NSMakeRange(5, 3)));
    [v setMarkedText:@"🌊a" selectedRange:NSMakeRange(2, 1) replacementRange:NSMakeRange(2, 4)];
    assert(NSEqualRanges(v.markedRange, NSMakeRange(2, 3)));
    assert(NSEqualRanges(v.selectedRange, NSMakeRange(4, 1)));
    [v setMarkedText:@"corrected" selectedRange:none replacementRange:v.markedRange];
    [v unmarkText];
    auto &edit = *static_cast<const GHOST_TEventImeData *>(sink.events.back()->getData());
    assert(edit.replacement_start == 2 && edit.replacement_end == 6);
    assert(NSEqualRanges(v.selectedRange, NSMakeRange(11, 0)));
    assert(sink.updates() == std::vector<std::string>({"|🌊a", "|corrected", "corrected|"}));

    [v setMarkedText:@"pending" selectedRange:none replacementRange:none];
    [v simulateInterpretedKey:NO];
    [v unmarkText];
    assert(!v.hasMarkedText && sink.keys == 2);
    assert(sink.events.back()->getType() == GHOST_kEventImeCompositionEnd);
    assert(sink.updates() == std::vector<std::string>({"|pending", "pending|"}));

    [v insertText:@"previous field"];
    [v beginIME:20 y:12 w:0 h:18 completed:false];
    assert(!sink.events.empty()); /* Moving the caret preserves the pending result. */
    [v endIME];
    [v beginIME:10 y:12 w:0 h:18 completed:true];
    assert(sink.events.empty());
    [v endIME];
    [v insertText:@"late"];
    assert(sink.events.empty());
    [v release];
  }
}
