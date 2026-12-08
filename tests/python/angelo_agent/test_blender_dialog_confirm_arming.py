# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A disclosing confirmation dialog (``dialog_disclosure.Dialog``) in the running app (2.3.0 roadmap s6, native
confirmation polish): its confirm is armed only once its build has been painted, and its size is Blender's own
measurement (``UILayout.angelo_dialog_disclosure``), never the estimate.

* A Return queued with the key that opens the dialog reaches it before its first frame: an ordinary dialog runs it
  (stock behaviour, the control), a disclosing one runs nothing and stays open; a Return after the paint runs it.
* Each open builds twice before any paint (the second draw reads the first build's measurement), and a growing dialog
  is offered while C's measurement fits its window even where the estimate refused it, then shows only the request
  to enlarge the window once it no longer fits.

GUI --factory-startup --enable-event-simulate only. No providers, accounts or paid calls.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
from pathlib import Path
import tempfile
import traceback

from _bpy import _angelo_jobs
import addon_utils
import bpy

assert '--factory-startup' in sys.argv and '--enable-event-simulate' in sys.argv and not bpy.app.background
OUT = Path(os.environ.get('ANGELO_QA_DIR') or Path(tempfile.gettempdir(), 'angelo-dialog-confirm-arming'))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_STATE_DIR=str(OUT / 'state'), ANGELO_CONNECTIONS_DIR=str(OUT / 'accounts'),
                  ANGELO_DISABLE_DEFAULT_CHAT='1')
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'scripts/addons_core'))
from angelo_agent import dialog_disclosure, ui  # noqa: E402
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)

ui._authentication.start = lambda *args, **kwargs: None
type(ui._authentication).start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable('angelo_agent', default_set=False, persistent=False)
bpy.context.preferences.view.show_splash = False

REPORT = {'checks': {}, 'steps': [], 'binary': bpy.app.binary_path}
STATE = {'draws': [], 'executed': {'disclose': 0, 'plain': 0}, 'cancelled': 0, 'withheld': 0, 'sentences': 6}
KEYS = {'plain': 'F6', 'disclose': 'F5'}   # Window keymap items: the dialog opens from the event queue.
SENTENCE = "Sentence {}: this confirmation bills an API account for one generation."


def check(name, ok, **info):
    REPORT['checks'][name] = bool(ok)
    REPORT['steps'].append({'check': name, 'ok': bool(ok), **info})


class QA_OT_dialog_disclose(bpy.types.Operator):
    bl_idname = "qa.dialog_disclose"
    bl_label = "Disclosing confirm"

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=420)

    def draw(self, context):
        if STATE.get('nested_popup_once'):
            STATE['nested_popup_once'] = False

            def draw_nested(popup, _ctx):
                STATE['nested_popup'] = {
                    'read': [float(v) for v in popup.layout.angelo_dialog_disclosure(disclosing=False)],
                    'mark': [float(v) for v in popup.layout.angelo_dialog_disclosure(disclosing=True)],
                    'measured': dialog_disclosure._measured(popup.layout),
                }
                popup.layout.label(text="Nested popup")

            context.window_manager.popup_menu(draw_nested, title="Nested")
        dialog = dialog_disclosure.Dialog('qa_dialog_confirm', 420)
        for index in range(STATE['sentences']):
            dialog.add(SENTENCE.format(index))
        seen = dialog_disclosure._measured(self.layout)
        estimate = dialog_disclosure.Dialog('qa_dialog_estimate', 420)
        for text, _icon in dialog.lines:
            estimate.add(text)
        estimated = estimate.fit(context)   # The rule before 2.3.0: the estimate alone (no layout).
        self._offered = offered = dialog.draw(self.layout, context)
        STATE['draws'].append({'sentences': STATE['sentences'], 'seen': None if seen is None else list(seen),
                               'offered': list(offered) if offered else False,
                               'estimate': list(estimate.needed), 'estimate_offered': bool(estimated)})

    def execute(self, context):
        if not dialog_disclosure.still_fits(context, getattr(self, '_offered', False)):
            STATE['withheld'] += 1   # As the product's operators do: an unoffered draw confirms nothing.
            return {'CANCELLED'}
        STATE['executed']['disclose'] += 1
        STATE['still_fits'] = True
        return {'FINISHED'}

    def cancel(self, context):
        STATE['cancelled'] += 1


class QA_OT_dialog_plain(bpy.types.Operator):
    bl_idname = "qa.dialog_plain"
    bl_label = "Plain confirm"

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=420)

    def draw(self, context):
        self.layout.label(text="An ordinary dialog: no disclosure.")

    def execute(self, context):
        STATE['executed']['plain'] += 1
        return {'FINISHED'}


def window():
    return bpy.context.window_manager.windows[0]


def key(kind, value, xy=None):
    kwargs = {'type': kind, 'value': value}
    if xy is not None:
        kwargs['x'], kwargs['y'] = int(xy[0]), int(xy[1])
    window().event_simulate(**kwargs)


def popup_buttons(win):
    """Native (block, text, x, y, w, h) rows for open popups in ``win`` (window pixels)."""
    ptr = win.as_pointer()
    return [(block, text, x, y, w, h)
            for p, block, text, _op, x, y, w, h in _angelo_jobs.popup_buttons()
            if p == ptr]


def dialog_buttons(win):
    """Native (block, text, x, y, w, h) rows for open confirmation dialogs in ``win``."""
    return [row for row in popup_buttons(win) if row[0] == 'wm_block_dialog_create']


def dialog_ok_rect(buttons):
    """Native (x, y, w, h) rectangle of the dialog's confirm button, or None."""
    return next(((x, y, w, h) for _block, text, x, y, w, h in buttons if text == 'OK' and w > 0 and h > 0), None)


def buttons_bounds(buttons):
    """Bounding (x, y, w, h) of ``buttons`` in window pixels, or None."""
    if not buttons:
        return None
    xmin = min(x for _b, _t, x, y, w, h in buttons)
    ymin = min(y for _b, _t, x, y, w, h in buttons)
    xmax = max(x + w for _b, _t, x, y, w, h in buttons)
    ymax = max(y + h for _b, _t, x, y, w, h in buttons)
    return (xmin, ymin, xmax - xmin, ymax - ymin)


def open_with_queued_return(name, xy=None):
    """The key that opens the dialog and a Return, queued together: the window manager handles both in one pass, so
    the Return reaches the dialog before its first frame (``bpy.app.timers`` run after event handling, so a dialog
    opened from a timer would be painted before any event queued with it)."""
    win = window()
    if xy is None:
        win_w, win_h = dialog_disclosure._window_pixels(win)
        xy = (win_w // 2, win_h // 2)
    win.cursor_warp(int(xy[0]), int(xy[1]))
    for kind in (KEYS[name], 'RET'):
        key(kind, 'PRESS', xy=xy)
        key(kind, 'RELEASE', xy=xy)


def steps():
    while not qa_boot.started():
        yield 0.2
    REPORT['window'] = [window().width, window().height]
    yield 0.5
    open_with_queued_return('plain')
    yield 1.0
    check('plain_dialog_runs_a_return_queued_before_its_first_frame', STATE['executed']['plain'] == 1,
          executed=STATE['executed']['plain'])
    STATE['draws'].clear()
    open_with_queued_return('disclose')
    yield 1.0
    draws = list(STATE['draws'])
    check('disclosing_dialog_runs_nothing_on_a_return_before_its_first_paint', STATE['executed']['disclose'] == 0,
          executed=STATE['executed']['disclose'])
    # The first build is the trial (no measurement yet); the one after it, and every later refresh of the open
    # dialog, read the same settled measurement.
    check('its_first_build_is_rebuilt_on_its_measurement_before_any_paint',
          len(draws) >= 2 and draws[0]['seen'] == [] and len(draws[1]['seen'] or ()) == 4
          and len(draws[1]['offered'] or ()) == 4 and all(d['seen'] == draws[1]['seen'] for d in draws[1:]),
          draws=draws)
    key('RET', 'PRESS')
    key('RET', 'RELEASE')
    yield 1.0
    check('a_return_after_the_paint_runs_it', STATE['executed']['disclose'] == 1 and STATE.get('still_fits'),
          executed=STATE['executed']['disclose'], still_fits=STATE.get('still_fits'))
    # A Return refused before the paint leaves an ordinary, cancellable dialog: Escape closes it, nothing runs.
    open_with_queued_return('disclose')
    yield 1.0
    key('ESC', 'PRESS')
    key('ESC', 'RELEASE')
    yield 1.0
    check('escape_after_a_refused_return_cancels_and_runs_nothing',
          STATE['executed']['disclose'] == 1 and STATE['cancelled'] >= 1,
          executed=STATE['executed']['disclose'], cancelled=STATE['cancelled'])
    # A foreign WindowManager.popup_menu() drawn inside the dialog's draw callback runs while the
    # outer dialog's factory is active: its lookup must return -1 (so Python keeps the estimate and
    # neither flag is set on the inner block), leaving the outer dialog to settle cleanly.
    STATE['draws'].clear()
    STATE['nested_popup'] = None
    STATE['nested_popup_once'] = True
    win = window()
    win_w, win_h = dialog_disclosure._window_pixels(win)
    win.cursor_warp(win_w // 2, win_h // 2)
    with bpy.context.temp_override(window=win, area=win.screen.areas[0]):
        bpy.ops.qa.dialog_disclose('INVOKE_DEFAULT')
    yield 0.6
    nested = STATE.get('nested_popup') or {}
    nested_draws = list(STATE['draws'])
    for _ in range(4):
        if not popup_buttons(win):
            break
        key('ESC', 'PRESS')
        key('ESC', 'RELEASE')
        yield 0.3
    check('nested_popup_menu_gets_sentinel_not_outer_measurement',
          nested.get('read') == [-1.0, -1.0, -1.0, -1.0]
          and nested.get('mark') == [-1.0, -1.0, -1.0, -1.0]
          and nested.get('measured') is None
          and len(nested_draws) >= 2 and nested_draws[0]['seen'] == []
          and len(nested_draws[1]['seen'] or ()) == 4
          and all(d['seen'] == nested_draws[1]['seen'] for d in nested_draws[1:]),
          nested=nested, draws=nested_draws)
    sweep = []
    for count in range(1, 80):
        STATE['sentences'], STATE['draws'] = count, []
        win = window()
        with bpy.context.temp_override(window=win, area=win.screen.areas[0]):
            bpy.ops.qa.dialog_disclose('INVOKE_DEFAULT')
        yield 0.4
        settled = STATE['draws'][-1] if STATE['draws'] else None
        if settled:
            sweep.append({'n': count, 'measured': settled['seen'], 'offered': bool(settled['offered']),
                          'estimate_h': settled['estimate'][1], 'estimate_offered': settled['estimate_offered'],
                          'draws': len(STATE['draws']), 'trial_first': STATE['draws'][0]['seen'] == [],
                          'settled': all(d['seen'] == STATE['draws'][1]['seen'] for d in STATE['draws'][1:])})
        if settled and not settled['offered']:
            # The request to enlarge, at the first size withheld: a Return after its paint reaches the
            # operator, which refuses the unoffered draw: nothing runs.
            before = (STATE['executed']['disclose'], STATE['withheld'])
            key('RET', 'PRESS')
            key('RET', 'RELEASE')
            yield 0.6
            REPORT['hint_return'] = {'executed': STATE['executed']['disclose'] - before[0],
                                     'withheld': STATE['withheld'] - before[1]}
            # Also queue Return with the opening event at this first withheld size, anchored away from
            # the window's edges: the hint's build is guarded before its first paint (both execution
            # counters stay unchanged, the hint remains open, and Escape closes it with exactly one
            # cancellation), and its compact popup lands at the original cursor rather than the
            # oversized trial build's clamped position.
            win_w, win_h = dialog_disclosure._window_pixels(win)
            anchor = (int(win_w * 0.55), int(win_h * 0.45))
            before_queued = (STATE['executed']['disclose'], STATE['withheld'], STATE['cancelled'])
            STATE['draws'].clear()
            open_with_queued_return('disclose', xy=anchor)
            yield 1.0
            open_buttons = dialog_buttons(win)
            after_queued = (STATE['executed']['disclose'], STATE['withheld'], STATE['cancelled'])
            hint_ok = dialog_ok_rect(open_buttons)
            hint_bounds = buttons_bounds(open_buttons)
            hint_draws = list(STATE['draws'])
            key('ESC', 'PRESS', xy=anchor)
            key('ESC', 'RELEASE', xy=anchor)
            yield 0.6
            after_escape = (STATE['executed']['disclose'], STATE['withheld'], STATE['cancelled'])
            closed_buttons = dialog_buttons(win)
            # Control: an ordinary compact dialog opened at the exact same cursor anchor.
            win.cursor_warp(anchor[0], anchor[1])
            with bpy.context.temp_override(window=win, area=win.screen.areas[0]):
                bpy.ops.qa.dialog_plain('INVOKE_DEFAULT')
            yield 0.5
            plain_buttons = dialog_buttons(win)
            plain_ok = dialog_ok_rect(plain_buttons)
            plain_bounds = buttons_bounds(plain_buttons)
            key('ESC', 'PRESS', xy=anchor)
            key('ESC', 'RELEASE', xy=anchor)
            yield 0.4
            REPORT['hint_queued_return'] = {
                'sentences': count,
                'anchor': list(anchor),
                'executed_after_queued': after_queued[0] - before_queued[0],
                'withheld_after_queued': after_queued[1] - before_queued[1],
                'cancelled_after_queued': after_queued[2] - before_queued[2],
                'open_after_queued': bool(open_buttons),
                'hint_offered': bool(hint_draws and hint_draws[-1]['offered']),
                'executed_after_escape': after_escape[0] - before_queued[0],
                'withheld_after_escape': after_escape[1] - before_queued[1],
                'cancelled_after_escape': after_escape[2] - before_queued[2],
                'closed_after_escape': not closed_buttons,
                'hint_ok_rect': list(hint_ok) if hint_ok else None,
                'hint_bounds': list(hint_bounds) if hint_bounds else None,
                'plain_ok_rect': list(plain_ok) if plain_ok else None,
                'plain_bounds': list(plain_bounds) if plain_bounds else None,
            }
            break
        key('ESC', 'PRESS')
        key('ESC', 'RELEASE')
        yield 0.3
    REPORT['sweep'] = sweep
    check('some_dialog_fits_by_its_measurement_where_the_estimate_refused',
          any(row['offered'] and not row['estimate_offered'] for row in sweep))
    check('measured_heights_are_below_the_estimate',
          bool(sweep) and all(row['measured'] and row['measured'][1] < row['estimate_h'] for row in sweep))
    check('a_dialog_too_tall_for_its_window_shows_the_request_instead', bool(sweep) and not sweep[-1]['offered'])
    check('every_open_settles_after_one_trial_build', bool(sweep) and all(
        row['draws'] >= 2 and row['trial_first'] and row['settled'] for row in sweep))
    hint = REPORT.get('hint_return') or {}
    check('a_return_on_the_request_to_enlarge_runs_nothing', hint.get('executed') == 0 and hint.get('withheld') == 1,
          hint=hint)
    queued = REPORT.get('hint_queued_return') or {}
    check('a_queued_return_on_the_request_to_enlarge_leaves_it_open_for_escape',
          queued.get('executed_after_queued') == 0 and queued.get('withheld_after_queued') == 0
          and queued.get('cancelled_after_queued') == 0 and queued.get('open_after_queued') is True
          and queued.get('hint_offered') is False
          and queued.get('executed_after_escape') == 0 and queued.get('withheld_after_escape') == 0
          and queued.get('cancelled_after_escape') == 1 and queued.get('closed_after_escape') is True,
          queued=queued)
    anchor = queued.get('anchor')
    hint_ok = queued.get('hint_ok_rect')
    plain_ok = queued.get('plain_ok_rect')
    hint_bounds = queued.get('hint_bounds')
    trial_measured = sweep[-1]['measured'] if sweep else None
    check('compact_enlarge_hint_places_at_the_original_cursor',
          bool(anchor and hint_ok and plain_ok and hint_bounds and trial_measured)
          and hint_ok[0] - 2.0 <= anchor[0] <= hint_ok[0] + hint_ok[2] + 2.0
          and hint_ok[1] - 2.0 <= anchor[1] <= hint_ok[1] + hint_ok[3] + 2.0
          and abs(hint_ok[0] - plain_ok[0]) <= 2.0 and abs(hint_ok[1] - plain_ok[1]) <= 2.0
          and hint_bounds[3] < trial_measured[1],
          anchor=anchor, hint_ok=hint_ok, plain_ok=plain_ok, hint_bounds=hint_bounds, trial_measured=trial_measured)


GENERATOR = [None]


def tick():
    try:
        if GENERATOR[0] is None:
            GENERATOR[0] = steps()
        return next(GENERATOR[0])
    except StopIteration:
        return finish()
    except Exception:
        return finish(traceback.format_exc())


def finish(error=None):
    REPORT.update(success=error is None and bool(REPORT['checks']) and all(REPORT['checks'].values()), error=error)
    log = Path(os.environ.get('ANGELO_QA_LOG', str(OUT) + '.log'))
    if log.is_file() and any(marker in log.read_text(errors='replace') for marker in ('BLI_assert failed', 'Segmentation fault')):
        REPORT.update(success=False, error='Native assertion/segmentation failure')
    (OUT / 'dialog-confirm-arming.json').write_text(json.dumps(REPORT, indent=2))
    print('ANGELO_DIALOG_CONFIRM_ARMING', json.dumps(REPORT), flush=True)
    bpy.ops.wm.quit_blender()
    return None


bpy.utils.register_class(QA_OT_dialog_disclose)
bpy.utils.register_class(QA_OT_dialog_plain)
_keymap = bpy.context.window_manager.keyconfigs.addon.keymaps.new('Window', space_type='EMPTY')
_keymap.keymap_items.new(QA_OT_dialog_disclose.bl_idname, KEYS['disclose'], 'PRESS')
_keymap.keymap_items.new(QA_OT_dialog_plain.bl_idname, KEYS['plain'], 'PRESS')
bpy.app.timers.register(tick, first_interval=1.0, persistent=True)
