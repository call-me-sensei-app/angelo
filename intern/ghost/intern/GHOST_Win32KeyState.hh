/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup GHOST
 *
 * Platform-independent Win32 key-gesture tracking: physical source encoding, application
 * activation inheritance snapshots, E0 twin aliasing limited to dual-source virtual keys with
 * exact-over-alias precedence, and scanned/scanless reconciliation. Used directly by
 * #GHOST_SystemWin32 and unit-tested on every platform.
 */

#pragma once

#include <bitset>
#include <cstdint>
#include <iterator>
#include <map>
#include <set>
#include <vector>

#include "GHOST_Types.hh"

class GHOST_Win32KeyState {
 public:
  /** Win32 virtual key constants (fixed ABI values, independent of `<windows.h>`). */
  static constexpr unsigned char kVkReturn = 0x0D;
  static constexpr unsigned char kVkShift = 0x10;
  static constexpr unsigned char kVkControl = 0x11;
  static constexpr unsigned char kVkMenu = 0x12;
  static constexpr unsigned char kVkPrior = 0x21;
  static constexpr unsigned char kVkNext = 0x22;
  static constexpr unsigned char kVkEnd = 0x23;
  static constexpr unsigned char kVkHome = 0x24;
  static constexpr unsigned char kVkLeft = 0x25;
  static constexpr unsigned char kVkUp = 0x26;
  static constexpr unsigned char kVkRight = 0x27;
  static constexpr unsigned char kVkDown = 0x28;
  static constexpr unsigned char kVkInsert = 0x2D;
  static constexpr unsigned char kVkDelete = 0x2E;
  static constexpr unsigned char kVkLWin = 0x5B;
  static constexpr unsigned char kVkRWin = 0x5C;
  static constexpr unsigned char kVkLShift = 0xA0;
  static constexpr unsigned char kVkRShift = 0xA1;
  static constexpr unsigned char kVkLControl = 0xA2;
  static constexpr unsigned char kVkRControl = 0xA3;
  static constexpr unsigned char kVkLMenu = 0xA4;
  static constexpr unsigned char kVkRMenu = 0xA5;

  /** High-bit tag for scanless sources (`MakeCode == 0`): GHOST's key names it. */
  static constexpr uint32_t kScanlessTag = 0x10000u;

  struct InheritedEntry {
    unsigned char vk = 0;
    bool is_exact = false;
  };

  struct EventDecision {
    /** Physical source tracked by Win32 GHOST (`< kScanlessTag` carries make code + E0/E1). */
    uint32_t source = 0;
    /** Code passed to #GHOST_EventKey::setPhysicalKey (0 when scanless). */
    unsigned int physical_key = 0;
    /** True when this is the first delivered event of a source inherited across activation. */
    bool is_inherited = false;
    /** True when a non-modifier make repeats a held or inherited source. */
    bool is_repeat = false;
    /** Owning activation virtual key to reconcile on break (0 if none). */
    unsigned char reconcile_vk = 0;
    /** Secondary unmapped activation virtual key to reconcile on break (0 if none). */
    unsigned char reconcile_unmapped_vk = 0;
  };

  /** True for family modifier VKs whose left/right sides are read individually. */
  static bool is_family_modifier_vk(const unsigned char vk)
  {
    return vk == kVkShift || vk == kVkControl || vk == kVkMenu;
  }

  /**
   * True strictly for virtual keys that genuinely share two physical keys across regular and E0
   * scan codes: main/keypad Enter and the dedicated navigation/editing keys shared with the numpad
   * when NumLock is off. Distinct VKs that happen to share a low scan byte (e.g. main `/` `0x35`
   * vs keypad Divide `E0 35`, numpad `*` `0x37` vs PrintScreen `E0 37`) are never aliased.
   */
  static bool is_dual_source_vk(const unsigned char vk)
  {
    switch (vk) {
      case kVkReturn:
      case kVkPrior:
      case kVkNext:
      case kVkEnd:
      case kVkHome:
      case kVkLeft:
      case kVkUp:
      case kVkRight:
      case kVkDown:
      case kVkInsert:
      case kVkDelete:
        return true;
      default:
        return false;
    }
  }

  /** A modifier's side-specific virtual key (raw input reports only its family's); \a vk
   * otherwise. */
  static unsigned char side_vk(const GHOST_TKey key, const unsigned char vk)
  {
    switch (key) {
      case GHOST_kKeyLeftShift:
        return kVkLShift;
      case GHOST_kKeyRightShift:
        return kVkRShift;
      case GHOST_kKeyLeftControl:
        return kVkLControl;
      case GHOST_kKeyRightControl:
        return kVkRControl;
      case GHOST_kKeyLeftAlt:
        return kVkLMenu;
      case GHOST_kKeyRightAlt:
        return kVkRMenu;
      case GHOST_kKeyLeftOS:
        return kVkLWin;
      case GHOST_kKeyRightOS:
        return kVkRWin;
      default:
        return vk;
    }
  }

  /** Side-specific modifier VK -> GHOST key, or `GHOST_kKeyUnknown` for other VKs. */
  static GHOST_TKey side_modifier_ghost_key(const unsigned char vk)
  {
    switch (vk) {
      case kVkLShift:
        return GHOST_kKeyLeftShift;
      case kVkRShift:
        return GHOST_kKeyRightShift;
      case kVkLControl:
        return GHOST_kKeyLeftControl;
      case kVkRControl:
        return GHOST_kKeyRightControl;
      case kVkLMenu:
        return GHOST_kKeyLeftAlt;
      case kVkRMenu:
        return GHOST_kKeyRightAlt;
      case kVkLWin:
        return GHOST_kKeyLeftOS;
      case kVkRWin:
        return GHOST_kKeyRightOS;
      default:
        return GHOST_kKeyUnknown;
    }
  }

  /** Scanless source encoding for a GHOST key. */
  static uint32_t scanless_source(const GHOST_TKey key)
  {
    return kScanlessTag | uint32_t(key);
  }

  /** Raw packet physical source: make code with E0/E1 prefixes, or GHOST's key when scanless. */
  static uint32_t key_source(const uint16_t make_code,
                             const bool is_e0,
                             const bool is_e1,
                             const GHOST_TKey key)
  {
    if (make_code == 0) {
      return scanless_source(key);
    }
    return uint32_t(make_code) | (is_e0 ? 0x100u : 0u) | (is_e1 ? 0x200u : 0u);
  }

  /** Convert a `MapVirtualKeyExW(..., MAPVK_VK_TO_VSC_EX, ...)` result to our scan source
   * encoding, or 0 when the layout maps no scan code. */
  static uint32_t scan_source_from_map_vk(const uint32_t mapped_scan)
  {
    if ((mapped_scan & 0xffu) == 0) {
      return 0;
    }
    return (mapped_scan & 0xffu) | (((mapped_scan >> 8) == 0xe0u) ? 0x100u : 0u) |
           (((mapped_scan >> 8) == 0xe1u) ? 0x200u : 0u);
  }

  /** Clear all tracked state on activation or deactivation. */
  void reset()
  {
    keys_down_.clear();
    keys_delivered_.clear();
    inherited_sources_.clear();
    inherited_vk_list_.clear();
    inherited_vks_.reset();
    unmapped_inherited_vks_.reset();
  }

  /**
   * Snapshot one virtual key currently down at application activation.
   *
   * \param vk: Virtual key (1..255); family modifier VKs are skipped (caller reads `VK_L*`/`VK_R*`).
   * \param mapped_scan: Result of `MapVirtualKeyExW(vk, MAPVK_VK_TO_VSC_EX, keylayout_)`.
   * \param convert_key_fn: Callable `(short vk, short scan_code, short extend) -> GHOST_TKey`.
   */
  template<typename ConvertKeyFn>
  void record_activation_vk(const unsigned char vk,
                            const uint32_t mapped_scan,
                            ConvertKeyFn &&convert_key_fn)
  {
    if (vk == 0 || is_family_modifier_vk(vk)) {
      return;
    }

    const uint32_t exact_scan = scan_source_from_map_vk(mapped_scan);
    if (exact_scan != 0) {
      /* Record both the physical scan source (for scanned packets, surviving layout switches) and
       * the virtual key itself (so a MakeCode == 0 raw packet for this VK still matches). */
      record_inherited_vk(vk);
      record_inherited_source(exact_scan, vk, true);
      if (is_dual_source_vk(vk)) {
        record_inherited_source(exact_scan ^ 0x100u, vk, false);
      }
      return;
    }

    /* Layout gave no scan code (some media keys, or non-keyboard VKs such as mouse buttons): only
     * track VKs that correspond to a GHOST keyboard key. Remembering the VK in both sets lets both
     * scanless and scanned hardware packets for it match as inherited. */
    const GHOST_TKey key = (side_modifier_ghost_key(vk) != GHOST_kKeyUnknown) ?
                               side_modifier_ghost_key(vk) :
                               convert_key_fn(short(vk), 0, 0);
    if (key != GHOST_kKeyUnknown) {
      record_inherited_vk(vk);
      unmapped_inherited_vks_.set(vk);
    }
  }

  /**
   * Reset prior state and, when \a active is true, snapshot every down virtual key.
   *
   * \param is_vk_down_fn: Callable `(unsigned char vk) -> bool`.
   * \param map_vk_to_vsc_ex_fn: Callable `(unsigned char vk) -> uint32_t`.
   * \param convert_key_fn: Callable `(short vk, short scan_code, short extend) -> GHOST_TKey`.
   */
  template<typename IsVkDownFn, typename MapVkToVscExFn, typename ConvertKeyFn>
  void keyboard_activated(const bool active,
                          IsVkDownFn &&is_vk_down_fn,
                          MapVkToVscExFn &&map_vk_to_vsc_ex_fn,
                          ConvertKeyFn &&convert_key_fn)
  {
    reset();
    if (!active) {
      return;
    }
    for (int vk = 1; vk < 256; vk++) {
      const unsigned char uvk = static_cast<unsigned char>(vk);
      if (is_family_modifier_vk(uvk) || !is_vk_down_fn(uvk)) {
        continue;
      }
      record_activation_vk(uvk, map_vk_to_vsc_ex_fn(uvk), convert_key_fn);
    }
  }

  /**
   * Resolve a raw keyboard packet's physical source, inheritance, non-modifier repeat/down-set
   * update, and any break reconciliation virtual key(s).
   *
   * Call #mark_delivered(decision.source) only if the event is actually emitted (not filtered as a
   * repeated modifier or consumed by an IME).
   */
  EventDecision process_key(const unsigned char raw_vk,
                            const uint16_t make_code,
                            const bool is_e0,
                            const bool is_e1,
                            const GHOST_TKey key,
                            const bool key_down)
  {
    EventDecision out;
    const unsigned char vk_index = side_vk(key, raw_vk);
    uint32_t source = key_source(make_code, is_e0, is_e1, key);
    if (!key_down && make_code == 0 && key != GHOST_kKeyUnknown && !keys_down_.count(source)) {
      /* A break without a scan code whose make had one: recover the make's physical source. */
      for (const auto &down : keys_down_) {
        if (down.second == key) {
          source = down.first;
          break;
        }
      }
    }

    /* Check for an inheritance candidate before searching #keys_delivered_, so ordinary input with
     * an empty activation snapshot pays zero map/set lookup cost. Exact entries match by physical
     * scan alone (surviving layout switches); approximate dual-source E0 twin aliases require both
     * the scan code and the normalized VK to match (keeping e.g. dedicated Home `E0 47` distinct
     * from keypad 7 `VK_NUMPAD7` at `0x47` when Num Lock is on). */
    bool has_inherited_candidate = false;
    unsigned char matched_vk = 0;
    unsigned char matched_unmapped_vk = 0;
    if (inherited_vks_.any()) {
      if (source < kScanlessTag) {
        const auto it = inherited_sources_.find(source);
        if (it != inherited_sources_.end() && inherited_entry_matches(it->second, vk_index)) {
          has_inherited_candidate = true;
          matched_vk = it->second.vk;
        }
        if (vk_index != 0 && unmapped_inherited_vks_.test(vk_index)) {
          has_inherited_candidate = true;
          if (vk_index != matched_vk) {
            matched_unmapped_vk = vk_index;
          }
        }
      }
      else if (vk_index != 0 && inherited_vks_.test(vk_index)) {
        /* Scanless source (`MakeCode == 0`): no scan code was sent, so match the down virtual key
         * directly (side-specific for modifiers), whether or not the layout mapped a scan code. */
        has_inherited_candidate = true;
        matched_vk = vk_index;
      }
    }

    const bool is_inherited =
        has_inherited_candidate && key != GHOST_kKeyUnknown && !keys_delivered_.count(source);

    bool is_repeat = false;
    if (!GHOST_KEY_MODIFIER_CHECK(key) && key != GHOST_kKeyUnknown) {
      /* Repeats of non-modifier keys by physical source: a make of a key whose make was seen and
       * whose break was not is its repeat, however other keys' makes interleave. */
      if (key_down) {
        is_repeat = keys_down_.count(source) || is_inherited;
        keys_down_[source] = key;
      }
      else {
        keys_down_.erase(source);
      }
    }

    if (!key_down) {
      out.reconcile_vk = matched_vk;
      out.reconcile_unmapped_vk = matched_unmapped_vk;
    }

    out.source = source;
    out.physical_key = (source < kScanlessTag) ? static_cast<unsigned int>(source) : 0u;
    out.is_inherited = is_inherited;
    out.is_repeat = is_repeat;
    return out;
  }

  /** Record that an event for \a source was actually delivered to Blender (no longer inherited). */
  void mark_delivered(const uint32_t source)
  {
    if (inherited_vks_.any()) {
      keys_delivered_.insert(source);
    }
  }

  /**
   * Forget inherited sources whose virtual key is now up (only \a only_vk's, unless -1), once no
   * raw input waits: a later make of any is a fresh press, whatever events were queued behind its
   * last break. A key that went up while it was sampled has its break queued: it stays, so that
   * break arrives inherited.
   */
  template<typename IsVkDownFn, typename RawInputWaitingFn>
  void forget_inherited_up(const int only_vk,
                           IsVkDownFn &&is_vk_down_fn,
                           RawInputWaitingFn &&raw_input_waiting_fn)
  {
    if (inherited_vks_.none() || raw_input_waiting_fn()) {
      return;
    }
    std::bitset<256> up;
    if (only_vk >= 0) {
      if (only_vk < 256 && inherited_vks_.test(size_t(only_vk)) &&
          !is_vk_down_fn(static_cast<unsigned char>(only_vk)))
      {
        up.set(size_t(only_vk));
      }
    }
    else {
      for (const unsigned char vk : inherited_vk_list_) {
        if (!is_vk_down_fn(vk)) {
          up.set(vk);
        }
      }
    }
    if (up.none() || raw_input_waiting_fn()) {
      return;
    }
    inherited_vks_ &= ~up;
    unmapped_inherited_vks_ &= ~up;
    size_t keep = 0;
    for (const unsigned char vk : inherited_vk_list_) {
      if (!up.test(vk)) {
        inherited_vk_list_[keep++] = vk;
      }
    }
    inherited_vk_list_.resize(keep);
    for (auto it = inherited_sources_.begin(); it != inherited_sources_.end();) {
      it = up.test(it->second.vk) ? inherited_sources_.erase(it) : std::next(it);
    }
    if (inherited_vks_.none()) {
      keys_delivered_.clear();
    }
  }

  const std::map<uint32_t, InheritedEntry> &inherited_sources() const
  {
    return inherited_sources_;
  }
  const std::bitset<256> &inherited_vks() const
  {
    return inherited_vks_;
  }
  const std::bitset<256> &unmapped_inherited_vks() const
  {
    return unmapped_inherited_vks_;
  }
  const std::map<uint32_t, GHOST_TKey> &keys_down() const
  {
    return keys_down_;
  }
  const std::set<uint32_t> &keys_delivered() const
  {
    return keys_delivered_;
  }

 private:
  static bool inherited_entry_matches(const InheritedEntry &entry, const unsigned char vk_index)
  {
    return entry.is_exact || entry.vk == vk_index;
  }

  void record_inherited_vk(const unsigned char vk)
  {
    if (!inherited_vks_.test(vk)) {
      inherited_vks_.set(vk);
      inherited_vk_list_.push_back(vk);
    }
  }

  void record_inherited_source(const uint32_t source,
                               const unsigned char vk,
                               const bool is_exact)
  {
    auto it = inherited_sources_.find(source);
    if (it == inherited_sources_.end()) {
      inherited_sources_.emplace(source, InheritedEntry{vk, is_exact});
    }
    else if (is_exact && !it->second.is_exact) {
      /* Exact entries take precedence over dual-source E0 twin aliases (for example, `VK_NUMPAD4`
       * at `0x4B` overwrites `VK_LEFT`'s non-E0 alias at `0x4B` even though `VK_LEFT` is visited
       * first). */
      it->second = InheritedEntry{vk, true};
    }
  }

  /** Non-modifier keys whose make was seen and whose break was not, by physical source, with
   * their GHOST key (a scanless break recovers its scanned make's source by it). */
  std::map<uint32_t, GHOST_TKey> keys_down_;
  /** Scanned physical sources down when the application was last activated, with their owning VK
   * and whether the entry is exact vs a dual-source E0 twin alias. */
  std::map<uint32_t, InheritedEntry> inherited_sources_;
  /** Active inherited VKs (1-to-1 with set bits in #inherited_vks_) for tight drain scans. */
  std::vector<unsigned char> inherited_vk_list_;
  /** Every keyboard VK down at the last activation (superset of #inherited_sources_ and
   * #unmapped_inherited_vks_): used to match scanless (`MakeCode == 0`) packets and gate
   * inheritance checks on ordinary input. */
  std::bitset<256> inherited_vks_;
  /** Subset of #inherited_vks_ for which the active layout gave no scan code: lets scanned
   * hardware packets for those VKs still match as inherited. */
  std::bitset<256> unmapped_inherited_vks_;
  /** Sources with an event delivered since the activation: no longer inherited. */
  std::set<uint32_t> keys_delivered_;
};
