# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Regression tests for Windows 11 Japanese IME text loss in GHOST Win32 and the composer.

Covers:
1. Value-copy ownership of ``GHOST_TEventImeData`` in ``GHOST_EventIME`` (``GHOST_ImeWin32.hh``)
   so trailing ``WM_IME_COMPOSITION`` / ``WM_IME_ENDCOMPOSITION`` in the same ``PeekMessage``
   loop cannot overwrite an already-queued commit's ``result`` before ``dispatchEvents()``.
2. ``lParam``-gated ``GetResult`` and clause/cursor-preserving ``GetComposition`` in
   ``GHOST_ImeWin32::UpdateInfo``.
3. Predicate-filtered ``GHOST_EventManager::removeTypeEventsIf`` in ``WM_IME_COMPOSITION`` so
   earlier queued committed results are never dropped when a second commit arrives.
4. Guarding ``ImmAssociateContextEx(..., IACE_DEFAULT)`` in ``GHOST_ImeWin32::BeginIME`` so
   caret repositions while IME is already enabled never disturb active Windows 11 compositions.
"""

import suite_isolation  # noqa: F401  First: never touch real provider state.

import contextlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE))
import test_native_composer_ime as ime_tests  # noqa: E402
from host_test_policy import environment_skip  # noqa: E402


def _cxx_command():
    if sys.platform == "win32":
        return None   # Mock <windows.h> harness is for POSIX hosts; Windows compiles GHOST_ImeWin32 natively.
    if sys.platform == "darwin" and shutil.which("xcrun"):
        return ["xcrun", "clang++"]
    for compiler in ("clang++", "g++", "c++"):
        if shutil.which(compiler):
            return [compiler]
    return None


_MOCK_WINDOWS_H = r"""
#pragma once
#include <cstdint>
#include <cstring>
#include <cwchar>
using HWND = void *; using HIMC = void *; using HKL = void *;
using UINT = unsigned int; using WPARAM = uintptr_t; using LPARAM = intptr_t;
using LRESULT = intptr_t; using BOOL = int; using DWORD = uint32_t; using LONG = int32_t;
using WCHAR = wchar_t; using LCID = uint32_t; using ulong = unsigned long;
constexpr BOOL TRUE = 1, FALSE = 0;
constexpr int LOCALE_NAME_MAX_LENGTH = 85;
constexpr uint32_t SORT_DEFAULT = 0, LOCALE_SISO639LANGNAME = 0x59, CP_UTF8 = 65001;
constexpr DWORD IME_CMODE_ALPHANUMERIC = 0x0, IME_CMODE_NATIVE = 0x1, IME_CMODE_FULLSHAPE = 0x8;
constexpr DWORD IME_CMODE_NOCONVERSION = 0x100, IME_SMODE_NONE = 0x0;
constexpr LPARAM ISC_SHOWUICOMPOSITIONWINDOW = 0x80000000;
constexpr DWORD CFS_CANDIDATEPOS = 0x40, CFS_EXCLUDE = 0x80;
constexpr DWORD NI_COMPOSITIONSTR = 0x15, NI_CLOSECANDIDATE = 0x11;
constexpr DWORD CPS_COMPLETE = 0x1, CPS_CANCEL = 0x4, IACE_DEFAULT = 0x10;
constexpr LPARAM GCS_COMPSTR = 0x8, GCS_COMPATTR = 0x10, GCS_COMPCLAUSE = 0x20, GCS_CURSORPOS = 0x80;
constexpr LPARAM GCS_RESULTREADSTR = 0x200, GCS_RESULTREADCLAUSE = 0x400;
constexpr LPARAM GCS_RESULTSTR = 0x800, GCS_RESULTCLAUSE = 0x1000, CS_NOMOVECARET = 0x4000;
constexpr char ATTR_TARGET_CONVERTED = 1, ATTR_CONVERTED = 2, ATTR_TARGET_NOTCONVERTED = 3;
struct POINT { LONG x, y; };
struct RECT { LONG left, top, right, bottom; };
struct CANDIDATEFORM { DWORD dwIndex, dwStyle; POINT ptCurrentPos; RECT rcArea; };
#define LOWORD(v) (uint16_t((uintptr_t(v)) & 0xFFFF))
#define MAKELCID(lang, sort) ((LCID(sort) << 16) | LCID(lang))
HKL GetKeyboardLayout(DWORD);
int LCIDToLocaleName(LCID, WCHAR *, int, DWORD);
int GetLocaleInfoEx(const WCHAR *, uint32_t, WCHAR *, int);
int WideCharToMultiByte(uint32_t, DWORD, const WCHAR *, int, char *, int, const char *, BOOL *);
HIMC ImmGetContext(HWND);
BOOL ImmReleaseContext(HWND, HIMC);
BOOL ImmGetOpenStatus(HIMC);
BOOL ImmGetConversionStatus(HIMC, DWORD *, DWORD *);
BOOL ImmSetCandidateWindow(HIMC, CANDIDATEFORM *);
BOOL ImmNotifyIME(HIMC, DWORD, DWORD, DWORD);
LONG ImmGetCompositionStringW(HIMC, DWORD, void *, DWORD);
BOOL ImmAssociateContextEx(HWND, HIMC, DWORD);
BOOL CreateCaret(HWND, void *, int, int);
BOOL DestroyCaret();
BOOL SetCaretPos(int, int);
LRESULT DefWindowProc(HWND, UINT, WPARAM, LPARAM);
"""

_MOCK_UTFCONV_H = r"""
#pragma once
#include <cstddef>
#include <cstring>
#include <string>
inline std::string mock_wstr_to_utf8(const wchar_t *src) {
  std::string out;
  for (const wchar_t *p = src; p && *p; ++p) {
    uint32_t cp = uint32_t(*p);
    if (cp < 0x80) out.push_back(char(cp));
    else if (cp < 0x800) { out.push_back(char(0xC0 | (cp >> 6))); out.push_back(char(0x80 | (cp & 0x3F))); }
    else {
      out.push_back(char(0xE0 | (cp >> 12)));
      out.push_back(char(0x80 | ((cp >> 6) & 0x3F)));
      out.push_back(char(0x80 | (cp & 0x3F)));
    }
  }
  return out;
}
inline size_t count_utf_8_from_16(const wchar_t *src) { return mock_wstr_to_utf8(src).size() + 1; }
inline int conv_utf_16_to_8(const wchar_t *in, char *out, size_t size) {
  std::string u = mock_wstr_to_utf8(in);
  size_t n = u.size() < size ? u.size() : (size ? size - 1 : 0);
  if (size > 0) { std::memcpy(out, u.data(), n); out[n] = '\0'; }
  return 0;
}
"""

_HOST_HARNESS_CC = r"""
#include "MEM_guardedalloc.h"
#undef MEM_CXX_CLASS_ALLOC_FUNCS
#define MEM_CXX_CLASS_ALLOC_FUNCS(id)
#include "GHOST_EventManager.hh"
#include "GHOST_ImeWin32.hh"
#include "utfconv.hh"
#include <cassert>
#include <memory>
#include <string>
#include <vector>

struct MockImmState {
  std::wstring result_str, comp_str;
  std::string comp_attr;
  LONG cursor_pos = 0;
  int associate_default_calls = 0, set_candidate_calls = 0;
  int query_result_calls = 0, query_comp_calls = 0;
} g_imm;

HKL GetKeyboardLayout(DWORD) { return reinterpret_cast<HKL>(uintptr_t(0x0411)); }
int LCIDToLocaleName(LCID, WCHAR *out, int len, DWORD) { wcsncpy(out, L"ja-JP", len); return 6; }
int GetLocaleInfoEx(const WCHAR *, uint32_t, WCHAR *out, int len) { wcsncpy(out, L"ja", len); return 3; }
int WideCharToMultiByte(uint32_t, DWORD, const WCHAR *src, int, char *dst, int n, const char *, BOOL *) {
  std::string u = mock_wstr_to_utf8(src);
  size_t c = u.size() < size_t(n) ? u.size() : size_t(n - 1);
  memcpy(dst, u.data(), c); dst[c] = '\0'; return int(c + 1);
}
HIMC ImmGetContext(HWND) { return reinterpret_cast<HIMC>(uintptr_t(1)); }
BOOL ImmReleaseContext(HWND, HIMC) { return TRUE; }
BOOL ImmGetOpenStatus(HIMC) { return TRUE; }
BOOL ImmGetConversionStatus(HIMC, DWORD *c, DWORD *s) { *c = IME_CMODE_NATIVE; *s = IME_SMODE_NONE; return TRUE; }
BOOL ImmSetCandidateWindow(HIMC, CANDIDATEFORM *) { g_imm.set_candidate_calls++; return TRUE; }
BOOL ImmNotifyIME(HIMC, DWORD, DWORD, DWORD) { return TRUE; }
LONG ImmGetCompositionStringW(HIMC, DWORD idx, void *buf, DWORD blen) {
  auto copy_w = [&](const std::wstring &s, int &cnt) -> LONG {
    if (!buf) cnt++;
    LONG bytes = LONG(s.size() * sizeof(wchar_t));
    if (buf && bytes > 0) memcpy(buf, s.data(), blen < DWORD(bytes) ? blen : DWORD(bytes));
    return bytes;
  };
  if (idx == GCS_RESULTSTR) return copy_w(g_imm.result_str, g_imm.query_result_calls);
  if (idx == GCS_COMPSTR) return copy_w(g_imm.comp_str, g_imm.query_comp_calls);
  if (idx == GCS_COMPATTR) {
    LONG bytes = LONG(g_imm.comp_attr.size());
    if (buf && bytes > 0) memcpy(buf, g_imm.comp_attr.data(), blen < DWORD(bytes) ? blen : DWORD(bytes));
    return bytes;
  }
  return idx == GCS_CURSORPOS ? g_imm.cursor_pos : 0;
}
BOOL ImmAssociateContextEx(HWND, HIMC, DWORD flags) {
  if (flags == IACE_DEFAULT) g_imm.associate_default_calls++;
  return TRUE;
}
BOOL CreateCaret(HWND, void *, int, int) { return TRUE; }
BOOL DestroyCaret() { return TRUE; }
BOOL SetCaretPos(int, int) { return TRUE; }
LRESULT DefWindowProc(HWND, UINT, WPARAM, LPARAM) { return 0; }

struct Recorder : public GHOST_IEventConsumer {
  struct Entry { GHOST_TEventType type; GHOST_IWindow *window; std::string result, composite; };
  std::vector<Entry> log;
  bool processEvent(const GHOST_IEvent *ev) override {
    Entry e{ev->getType(), ev->getWindow(), "", ""};
    if (ev->getData()) {
      const auto *d = static_cast<const GHOST_TEventImeData *>(ev->getData());
      e.result = d->result; e.composite = d->composite;
    }
    log.push_back(std::move(e));
    return true;
  }
};

static bool is_preedit_only(const GHOST_IEvent *ev) {
  const auto *d = static_cast<const GHOST_TEventImeData *>(ev->getData());
  return d == nullptr || d->result.empty();
}

int main() {
  HWND hwnd = reinterpret_cast<HWND>(uintptr_t(0x100));
  auto *win1 = reinterpret_cast<GHOST_IWindow *>(uintptr_t(0x200));
  auto *win2 = reinterpret_cast<GHOST_IWindow *>(uintptr_t(0x300));
  GHOST_ImeWin32 ime;
  ime.UpdateInputLanguage();

  /* 1. Value-copy isolation across same-pump trailing WM_IME_COMPOSITION(0) + ResetComposition. */
  {
    GHOST_EventManager mgr;
    auto *rec = new Recorder();
    mgr.addConsumer(rec);
    g_imm.result_str = L"\u65e5\u672c\u8a9e";
    g_imm.comp_str = L"\u65e5\u672c\u8a9e";
    ime.UpdateInfo(hwnd, GCS_RESULTSTR);
    assert(ime.eventImeData.result == "\xe6\x97\xa5\xe6\x9c\xac\xe8\xaa\x9e");
    assert(ime.eventImeData.composite.empty());
    mgr.pushEvent(std::make_unique<GHOST_EventIME>(1, GHOST_kEventImeComposition, win1, &ime.eventImeData));
    g_imm.result_str.clear();
    g_imm.comp_str.clear();
    ime.UpdateInfo(hwnd, 0);
    assert(ime.eventImeData.result.empty());
    mgr.pushEvent(std::make_unique<GHOST_EventIME>(2, GHOST_kEventImeComposition, win1, &ime.eventImeData));
    ime.ResetComposition(hwnd);
    mgr.pushEvent(std::make_unique<GHOST_EventIME>(3, GHOST_kEventImeCompositionEnd, win1, &ime.eventImeData));
    mgr.dispatchEvents();
    assert(rec->log.size() == 3);
    assert(rec->log[0].result == "\xe6\x97\xa5\xe6\x9c\xac\xe8\xaa\x9e");
    assert(rec->log[1].result.empty());
    assert(rec->log[2].type == GHOST_kEventImeCompositionEnd);
  }

  /* 2. lParam gating: ignore stale GCS_RESULTSTR when unset; keep clause-attr updates; clear on 0. */
  {
    g_imm.query_result_calls = g_imm.query_comp_calls = 0;
    g_imm.result_str = L"\u65e5\u672c\u8a9e";
    g_imm.comp_str = L"\u306b\u307b\u3093\u3054";
    g_imm.comp_attr = std::string({ATTR_TARGET_CONVERTED, ATTR_TARGET_CONVERTED, ATTR_CONVERTED, ATTR_CONVERTED});
    g_imm.cursor_pos = 2;
    ime.UpdateInfo(hwnd, GCS_COMPATTR | GCS_CURSORPOS);
    assert(g_imm.query_result_calls == 0);
    assert(ime.eventImeData.result.empty());
    assert(ime.eventImeData.composite == "\xe3\x81\xab\xe3\x81\xbb\xe3\x82\x93\xe3\x81\x94");
    assert(ime.eventImeData.target_start == 0 && ime.eventImeData.target_end == 6);
    assert(ime.is_composing());
    g_imm.query_result_calls = g_imm.query_comp_calls = 0;
    ime.ResetComposition(hwnd);
    assert(!ime.is_composing() && ime.eventImeData.result.empty() && ime.eventImeData.composite.empty());
    ime.UpdateInfo(hwnd, 0);
    assert(g_imm.query_result_calls == 0 && g_imm.query_comp_calls == 0 && !ime.is_composing());
  }

  /* 3. removeTypeEventsIf drops same-window preedit-only updates, preserves earlier commits + other windows. */
  {
    GHOST_EventManager mgr;
    auto *rec = new Recorder();
    mgr.addConsumer(rec);
    GHOST_TEventImeData commit1{}, preedit{}, commit2{};
    commit1.result = "\xe6\x97\xa5\xe6\x9c\xac";
    preedit.composite = "\xe3\x81\x94";
    commit2.result = "\xe8\xaa\x9e";
    mgr.pushEvent(std::make_unique<GHOST_EventIME>(10, GHOST_kEventImeComposition, win1, &commit1));
    mgr.pushEvent(std::make_unique<GHOST_EventIME>(11, GHOST_kEventImeComposition, win1, &preedit));
    mgr.pushEvent(std::make_unique<GHOST_EventIME>(12, GHOST_kEventImeComposition, win2, &preedit));
    mgr.removeTypeEventsIf(GHOST_kEventImeComposition, win1, is_preedit_only);
    mgr.pushEvent(std::make_unique<GHOST_EventIME>(13, GHOST_kEventImeComposition, win1, &commit2));
    mgr.dispatchEvents();
    assert(rec->log.size() == 3);
    assert(rec->log[0].window == win1 && rec->log[0].result == "\xe6\x97\xa5\xe6\x9c\xac");
    assert(rec->log[1].window == win2 && rec->log[1].composite == "\xe3\x81\x94");
    assert(rec->log[2].window == win1 && rec->log[2].result == "\xe8\xaa\x9e");
  }

  /* 4. BeginIME does not re-call ImmAssociateContextEx(..., IACE_DEFAULT) on caret repositions. */
  {
    g_imm.associate_default_calls = g_imm.set_candidate_calls = 0;
    ime.EndIME(hwnd);
    ime.BeginIME(hwnd, GHOST_Rect(10, 10, 10, 28), true);
    assert(g_imm.associate_default_calls == 1);
    int after_enable = g_imm.set_candidate_calls;
    for (int i = 1; i <= 5; ++i) {
      ime.BeginIME(hwnd, GHOST_Rect(10 + i * 12, 10, 10 + i * 12, 28), false);
    }
    assert(g_imm.associate_default_calls == 1 && g_imm.set_candidate_calls > after_enable);
  }
  return 0;
}
"""


class Win32GhostImeSourceTests(unittest.TestCase):
    """Structural invariants across GHOST Win32 IME, GHOST_EventManager, and WM."""

    @staticmethod
    def read(relative):
        return (ROOT / relative).read_text(encoding="utf-8")

    def test_win32_ghost_event_ime_copies_data_by_value(self):
        header = self.read("intern/ghost/intern/GHOST_ImeWin32.hh")
        cls = header[header.index("class GHOST_EventIME"):header.index("struct ImeComposition")]
        self.assertIn("GHOST_TEventImeData event_ime_data_;", cls)
        self.assertIn("const GHOST_TEventImeData *customdata", cls)
        self.assertIn("this->event_ime_data_ = *customdata;", cls)
        self.assertIn("this->data_ = &this->event_ime_data_;", cls)
        self.assertNotIn("this->data_ = customdata;", cls)

    def test_win32_update_info_gates_result_on_lparam(self):
        header = self.read("intern/ghost/intern/GHOST_ImeWin32.hh")
        self.assertIn("void UpdateInfo(HWND window_handle, LPARAM lparam);", header)
        source = self.read("intern/ghost/intern/GHOST_ImeWin32.cc")
        fn = source[source.index("void GHOST_ImeWin32::UpdateInfo("):]
        self.assertIn("(lparam & GCS_RESULTSTR)", fn)
        self.assertIn("this->GetResult(window_handle, lparam, &resultInfo)", fn)
        self.assertNotIn("this->GetResult(window_handle, GCS_RESULTSTR", fn)

    def test_win32_composition_handler_preserves_earlier_committed_results(self):
        sys_win32 = self.read("intern/ghost/intern/GHOST_SystemWin32.cc")
        case = sys_win32[sys_win32.index("case WM_IME_COMPOSITION:"):sys_win32.index("case WM_IME_ENDCOMPOSITION:")]
        self.assertIn("ime->UpdateInfo(hwnd, lParam);", case)
        self.assertIn("eventManager->removeTypeEventsIf(", case)
        self.assertIn("ime_data->result.empty()", case)
        self.assertNotIn("removeTypeEvents(GHOST_kEventImeComposition, window)", case)

    def test_win32_begin_ime_does_not_reassociate_context_on_reposition(self):
        source = self.read("intern/ghost/intern/GHOST_ImeWin32.cc")
        fn = source[source.index("void GHOST_ImeWin32::BeginIME("):source.index("static void convert_utf16_to_utf8_len")]
        self.assertRegex(
            fn,
            r"if\s*\(!is_enable\)\s*\{[^}]*::ImmAssociateContextEx\(window_handle,\s*nullptr,\s*IACE_DEFAULT\);",
        )

    def test_wm_sets_composing_for_non_empty_composite_update(self):
        events = self.read("source/blender/windowmanager/intern/wm_event_system.cc")
        handlers = events[events.index("void wm_event_do_handlers("):]
        block = handlers[handlers.index("if (event->custom == EVT_DATA_IME)"):]
        block = block[:block.index("wm_event_custom_clear(event);")]
        self.assertIn("WM_IME_COMPOSITE_START", block)
        self.assertIn("!win.runtime->ime_data->composite.empty()", block)


class Win32GhostImeNativeExecutionTests(unittest.TestCase):
    """Compile and execute the real GHOST_ImeWin32 + GHOST_EventManager C++ sources."""

    def test_real_ghost_ime_win32_and_event_manager_preserve_japanese_commits(self):
        cxx = _cxx_command()
        if not cxx:
            self.skipTest(environment_skip("No host C++20 compiler available"))
        with tempfile.TemporaryDirectory(prefix="angelo-win32-ime-host-") as folder:
            tmp = Path(folder)
            (tmp / "windows.h").write_text(_MOCK_WINDOWS_H, encoding="utf-8")
            (tmp / "MEM_guardedalloc.h").write_text(
                "#pragma once\n#include <memory>\nusing uint = unsigned int;\n#define MEM_CXX_CLASS_ALLOC_FUNCS(id)\n",
                encoding="utf-8",
            )
            (tmp / "GHOST_WindowWin32.hh").write_text("#pragma once\n", encoding="utf-8")
            (tmp / "utfconv.hh").write_text(_MOCK_UTFCONV_H, encoding="utf-8")
            ime_cc = tmp / "GHOST_ImeWin32.cc"
            ime_cc.write_text((ROOT / "intern/ghost/intern/GHOST_ImeWin32.cc").read_text(encoding="utf-8"),
                              encoding="utf-8")
            harness = tmp / "host_test.cc"
            harness.write_text(_HOST_HARNESS_CC, encoding="utf-8")
            exe = tmp / "win32_ime_host"
            subprocess.run(
                [
                    *cxx, "-std=c++20", "-DWITH_INPUT_IME",
                    "-I", str(tmp),
                    "-I", str(ROOT / "intern/ghost"),
                    "-I", str(ROOT / "intern/ghost/intern"),
                    "-I", str(ROOT / "intern/guardedalloc"),
                    str(ROOT / "intern/ghost/intern/GHOST_EventManager.cc"),
                    str(ROOT / "intern/ghost/intern/GHOST_Rect.cc"),
                    str(ime_cc), str(harness), "-o", str(exe),
                ],
                check=True,
                timeout=120,
            )
            subprocess.run([str(exe)], check=True, timeout=30)


class Win32ComposerImeBehaviorTests(ime_tests.ComposerIme):
    """Python composer_ime regression scenarios matching Windows 11 MS-IME enter sequences."""

    def test_trailing_empty_composition_event_after_enter_commit_keeps_japanese_text(self):
        self.line.body, self.line.current_character = "", 0
        self.draw()
        self.compose("IME_COMPOSITE_START", "", 0)
        self.compose("IME_COMPOSITE_EVENT", "にほんご", 4, segment=(0, 4))
        self.compose("IME_COMPOSITE_EVENT", "", -1, result="日本語")
        self.compose("IME_COMPOSITE_EVENT", "", -1, result="")
        self.compose("IME_COMPOSITE_END")
        self.draw()
        self.assertEqual(self.line.body, "日本語")
        self.assertEqual(self.line.current_character, 3)
        self.assertIn("日本語", self.drawn_text())
        self.assertNotIn("composer_ime", self.state)

    def test_back_to_back_committed_results_in_one_pump_are_both_inserted(self):
        self.line.body, self.line.current_character = "", 0
        self.draw()
        self.compose("IME_COMPOSITE_START", "", 0)
        self.compose("IME_COMPOSITE_EVENT", "", -1, result="日本")
        self.compose("IME_COMPOSITE_EVENT", "", -1, result="語")
        self.compose("IME_COMPOSITE_END")
        self.assertEqual(self.line.body, "日本語")
        self.assertEqual(self.line.current_character, 3)

    def test_partial_clause_commit_keeps_remaining_composition_preview(self):
        self.line.body, self.line.current_character = "", 0
        self.draw()
        self.compose("IME_COMPOSITE_START", "", 0)
        self.compose("IME_COMPOSITE_EVENT", "いい天気", 4, result="今日は", segment=(0, 4))
        self.draw()
        self.assertEqual(self.line.body, "今日は")
        self.assertIn("今日はいい天気", self.drawn_text())
        self.compose("IME_COMPOSITE_EVENT", "", -1, result="いい天気")
        self.compose("IME_COMPOSITE_END")
        self.assertEqual(self.line.body, "今日はいい天気")

    def test_result_event_after_composing_flag_cleared_still_inserts_text(self):
        self.line.body, self.line.current_character = "テスト: ", 5
        self.draw()
        self.ime.composing = False
        self.ime.composition, self.ime.cursor, self.ime.result, self.ime.segment = "", -1, "完了", (-1, -1)
        self.ime.apply(self.context.window)
        self.assertEqual(self.send(self.event("IME_COMPOSITE_EVENT", *self.centre())), {'RUNNING_MODAL'})
        self.assertEqual(self.line.body, "テスト: 完了")
        self.assertEqual(self.line.current_character, 7)

    def test_enter_confirms_without_sending_then_next_enter_sends_confirmed_japanese(self):
        sent = []
        self.context.temp_override = lambda **_kw: contextlib.nullcontext()
        self.patch(sys.modules["angelo_agent.console"], "execute",
                   lambda ctx: (sent.append(self.line.body), {'FINISHED'})[1])
        self.line.body, self.line.current_character = "", 0
        self.draw()
        self.compose("IME_COMPOSITE_START", "", 0)
        self.compose("IME_COMPOSITE_EVENT", "日本語", 3, segment=(0, 3))
        self.assertEqual(self.send(self.event("RET", *self.centre())), {'RUNNING_MODAL'})
        self.assertEqual(sent, [])
        self.compose("IME_COMPOSITE_EVENT", "", -1, result="日本語")
        self.compose("IME_COMPOSITE_EVENT", "", -1, result="")
        self.compose("IME_COMPOSITE_END")
        self.send(self.event("RET", *self.centre(), value="RELEASE"))
        self.assertEqual(self.line.body, "日本語")
        self.assertEqual(self.send(self.event("RET", *self.centre())), {'RUNNING_MODAL'})
        self.assertEqual(sent, ["日本語"])


if __name__ == "__main__":
    unittest.main()
