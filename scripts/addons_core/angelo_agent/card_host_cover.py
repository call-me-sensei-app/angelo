# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A closed card's cover, cleared once no agent script runs (split from ``card_host_input``)."""

CLEAR_TRIES = 120   # A cover clear refused under a script is tried again this many times, a quarter second apart.


def _clear_after_script(window_uid, region_uid):
    """Clears the card's cover once no agent script runs: refused while one does (``GUARD.cover`` raises
    SCRIPT_RUNS), a stale cover kept every other surface's consent regions under it dead until the next card showed
    (break-it reviews of card-rtl e7d89c4 N6 and e959718f024 N5). The window and region are found again by session
    number at each try (the script may close them, and a new one can take a freed one's address); gone, C dropped
    the cover with them."""
    import bpy
    tries = [CLEAR_TRIES]

    def clear_cover():
        from . import grant_guard, live_windows
        window = live_windows.find(bpy.context.window_manager, live_windows.session(window_uid), live=False)
        if window is not None and live_windows.screenless(window):   # Between screens (a file load): try again.
            tries[0] -= 1
            return 0.25 if tries[0] > 0 else None
        region = None if window is None else next(
            (r for a in live_windows.areas(window) for r in a.regions if r.session_uid == region_uid), None)
        if region is None:
            return None
        try:
            grant_guard._authority().GUARD.cover(window.as_pointer(), "card", None, region.as_pointer())
        except PermissionError:
            tries[0] -= 1
            return 0.25 if tries[0] > 0 else None
        except (ValueError, TypeError, AttributeError):   # The region is gone: C dropped its cover with it.
            pass
        return None
    bpy.app.timers.register(clear_cover, first_interval=0.25)
