/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * Unified compiled checks for `WM_window_raise`, `WM_window_is_active`, and their `Window` RNA
 * bindings (`angelo_raise` and `angelo_is_active`), covering null/headless windows, exact GHOST
 * window targeting across same-size windows, restore-before-raise ordering, GHOST failure
 * propagation, and RNA metadata/invocation.
 */

#include "testing/testing.h"

#include <string>
#include <vector>

#include "BKE_gtest_base.hh"
#include "BKE_wm_runtime.hh"

#include "DNA_windowmanager_types.h"

#include "RNA_access.hh"
#include "RNA_prototypes.hh"

#include "WM_api.hh"

#include "GHOST_WindowNULL.hh"

namespace blender::tests {

namespace {

class RecordingGhostWindow : public GHOST_WindowNULL {
 public:
  GHOST_TWindowState state = GHOST_kWindowStateNormal;
  GHOST_TSuccess set_state_result = GHOST_kSuccess;
  GHOST_TSuccess set_order_result = GHOST_kSuccess;
  int set_state_calls = 0;
  int set_order_calls = 0;
  GHOST_TWindowOrder last_order = GHOST_kWindowOrderBottom;
  std::vector<std::string> calls;

  explicit RecordingGhostWindow(GHOST_TWindowState initial_state = GHOST_kWindowStateNormal)
      : GHOST_WindowNULL("test",
                         0,
                         0,
                         800,
                         600,
                         initial_state,
                         nullptr,
                         GHOST_kDrawingContextTypeNone,
                         GHOST_ContextParams{}),
        state(initial_state)
  {
  }

  GHOST_TWindowState getState() const override
  {
    return state;
  }

  GHOST_TSuccess setState(GHOST_TWindowState next_state) override
  {
    set_state_calls++;
    calls.push_back("setState:" + std::to_string(int(next_state)));
    if (set_state_result == GHOST_kSuccess) {
      state = next_state;
    }
    return set_state_result;
  }

  GHOST_TSuccess setOrder(GHOST_TWindowOrder order) override
  {
    set_order_calls++;
    last_order = order;
    calls.push_back("setOrder:" + std::to_string(int(order)));
    return set_order_result;
  }
};

class wm_angelo_window_raise : public bke::BlenderGTestBase {};

}  // namespace

TEST_F(wm_angelo_window_raise, NullAndHeadlessReturnFalse)
{
  EXPECT_FALSE(WM_window_raise(nullptr));

  wmWindow win = {};
  EXPECT_FALSE(WM_window_raise(&win));

  bke::WindowRuntime runtime = {};
  win.runtime = &runtime;
  EXPECT_FALSE(WM_window_raise(&win));
}

TEST_F(wm_angelo_window_raise, RaisesExactGhostWindowAndRestoresMinimized)
{
  RecordingGhostWindow ghost_a(GHOST_kWindowStateNormal);
  RecordingGhostWindow ghost_b(GHOST_kWindowStateMinimized);
  bke::WindowRuntime rt_a = {};
  bke::WindowRuntime rt_b = {};
  rt_a.ghostwin = static_cast<GHOST_IWindow *>(&ghost_a);
  rt_b.ghostwin = static_cast<GHOST_IWindow *>(&ghost_b);

  wmWindow win_a = {};
  wmWindow win_b = {};
  win_a.runtime = &rt_a;
  win_b.runtime = &rt_b;

  /* Same dimensions on both windows: raising win_a only touches ghost_a. */
  win_a.sizex = win_b.sizex = 1440;
  win_a.sizey = win_b.sizey = 900;
  EXPECT_TRUE(WM_window_raise(&win_a));
  EXPECT_EQ(ghost_a.set_state_calls, 0);
  EXPECT_EQ(ghost_a.set_order_calls, 1);
  EXPECT_EQ(ghost_a.last_order, GHOST_kWindowOrderTop);
  ASSERT_EQ(ghost_a.calls.size(), 1);
  EXPECT_EQ(ghost_a.calls[0], "setOrder:" + std::to_string(int(GHOST_kWindowOrderTop)));
  EXPECT_EQ(ghost_b.set_order_calls, 0);

  /* Minimized window restores before raising. */
  EXPECT_TRUE(WM_window_raise(&win_b));
  EXPECT_EQ(ghost_b.set_state_calls, 1);
  EXPECT_EQ(ghost_b.state, GHOST_kWindowStateNormal);
  EXPECT_EQ(ghost_b.set_order_calls, 1);
  EXPECT_EQ(ghost_b.last_order, GHOST_kWindowOrderTop);
  ASSERT_EQ(ghost_b.calls.size(), 2);
  EXPECT_EQ(ghost_b.calls[0], "setState:" + std::to_string(int(GHOST_kWindowStateNormal)));
  EXPECT_EQ(ghost_b.calls[1], "setOrder:" + std::to_string(int(GHOST_kWindowOrderTop)));
}

TEST_F(wm_angelo_window_raise, PropagatesGhostFailure)
{
  RecordingGhostWindow ghost(GHOST_kWindowStateNormal);
  bke::WindowRuntime rt = {};
  rt.ghostwin = static_cast<GHOST_IWindow *>(&ghost);
  wmWindow win = {};
  win.runtime = &rt;

  ghost.set_order_result = GHOST_kFailure;
  EXPECT_FALSE(WM_window_raise(&win));
  EXPECT_EQ(ghost.set_order_calls, 1);

  /* Failure of setState(Normal) alone (e.g. X11 maximize->fullscreen on/off->minimize while
   * unmapped) must NOT skip setOrder(Top): activation/deiconify must still be requested. */
  ghost.set_order_result = GHOST_kSuccess;
  ghost.state = GHOST_kWindowStateMinimized;
  ghost.set_state_result = GHOST_kFailure;
  EXPECT_TRUE(WM_window_raise(&win));
  EXPECT_EQ(ghost.set_state_calls, 1);
  EXPECT_EQ(ghost.set_order_calls, 2);

  /* If setOrder(Top) also fails after setState(Normal) fails, WM_window_raise returns false. */
  ghost.set_order_result = GHOST_kFailure;
  EXPECT_FALSE(WM_window_raise(&win));
  EXPECT_EQ(ghost.set_state_calls, 2);
  EXPECT_EQ(ghost.set_order_calls, 3);
}

TEST_F(wm_angelo_window_raise, ReportsActiveWindowFromManagerAndFlag)
{
  wmWindowManager wm = {};
  bke::WindowManagerRuntime wm_rt = {};
  wm.runtime = &wm_rt;

  wmWindow win_a = {};
  wmWindow win_b = {};
  EXPECT_FALSE(WM_window_is_active(&wm, nullptr));
  EXPECT_FALSE(WM_window_is_active(&wm, &win_a));

  win_a.active = 1;
  win_b.active = 1;
  wm_rt.winactive = &win_a;
  EXPECT_TRUE(WM_window_is_active(&wm, &win_a));
  EXPECT_FALSE(WM_window_is_active(&wm, &win_b));

  wm_rt.winactive = &win_b;
  EXPECT_FALSE(WM_window_is_active(&wm, &win_a));
  EXPECT_TRUE(WM_window_is_active(&wm, &win_b));

  /* Without a recorded winactive, falls back to win->active. */
  wm_rt.winactive = nullptr;
  EXPECT_TRUE(WM_window_is_active(&wm, &win_a));
  win_a.active = 0;
  EXPECT_FALSE(WM_window_is_active(&wm, &win_a));
}

TEST_F(wm_angelo_window_raise, RnaWindowRaiseAndActiveBindingsWork)
{
  /* Window.angelo_is_active: read-only boolean describing Blender's WM activation state. */
  PropertyRNA *active_prop = RNA_struct_type_find_property(RNA_Window, "angelo_is_active");
  ASSERT_NE(active_prop, nullptr);
  EXPECT_EQ(RNA_property_type(active_prop), PROP_BOOLEAN);
  EXPECT_EQ(RNA_property_flag(active_prop) & PROP_EDITABLE, 0);
  /* The whole sentence, with the product's name from the build's identity (ANGELO_PRODUCT_NAME, every compile
   * command's), never a brand spelled here: "the operating system's window manager" would say something else. */
  EXPECT_STREQ(RNA_property_ui_description_raw(active_prop),
               "Whether this window is currently active in " ANGELO_PRODUCT_NAME "'s window manager");

  /* Window.angelo_raise: callable RNA method returning boolean "raised". */
  FunctionRNA *raise_func = RNA_struct_find_function(RNA_Window, "angelo_raise");
  ASSERT_NE(raise_func, nullptr);

  wmWindowManager wm = {};
  bke::WindowManagerRuntime wm_rt = {};
  wm.runtime = &wm_rt;

  wmWindow win = {};
  bke::WindowRuntime win_rt = {};
  win_rt.ghostwin = nullptr;
  win.runtime = &win_rt;
  win.active = 0;

  PointerRNA win_ptr = RNA_pointer_create_discrete(&wm.id, RNA_Window, &win);
  EXPECT_FALSE(RNA_boolean_get(&win_ptr, "angelo_is_active"));

  win.active = 1;
  wm_rt.winactive = &win;
  EXPECT_TRUE(RNA_boolean_get(&win_ptr, "angelo_is_active"));

  /* Calling Window.angelo_raise() via RNA without a native window returns false. */
  auto call_raise = [&]() -> bool {
    ParameterList parms;
    RNA_parameter_list_create(&parms, &win_ptr, raise_func);
    RNA_function_call(nullptr, nullptr, &win_ptr, raise_func, &parms);
    void *ret_ptr = nullptr;
    RNA_parameter_get_lookup(&parms, "raised", &ret_ptr);
    EXPECT_NE(ret_ptr, nullptr);
    const bool raised = ret_ptr != nullptr && *static_cast<bool *>(ret_ptr);
    RNA_parameter_list_free(&parms);
    return raised;
  };

  EXPECT_FALSE(call_raise());

  /* With a native GHOST window, RNA Window.angelo_raise() returns true and invokes setOrder. */
  RecordingGhostWindow ghost(GHOST_kWindowStateNormal);
  win_rt.ghostwin = static_cast<GHOST_IWindow *>(&ghost);
  EXPECT_TRUE(call_raise());
  ASSERT_EQ(ghost.calls.size(), 1);
  EXPECT_EQ(ghost.calls[0], "setOrder:" + std::to_string(int(GHOST_kWindowOrderTop)));

  /* GHOST failure propagates through RNA Window.angelo_raise() as false. */
  ghost.set_order_result = GHOST_kFailure;
  EXPECT_FALSE(call_raise());
  EXPECT_EQ(ghost.set_order_calls, 2);
}

}  // namespace blender::tests
