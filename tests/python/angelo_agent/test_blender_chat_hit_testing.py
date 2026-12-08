# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Real native scissored approval/retained-preview controls and composer input.

GUI --factory-startup --enable-event-simulate only. All snapshots, preferences,
accounts and quit recovery are disposable; no providers/auth/paid calls/builds.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import os
from pathlib import Path
import sys
import tempfile
import time
import traceback
from types import SimpleNamespace

import addon_utils
import bpy

assert '--factory-startup' in sys.argv and '--enable-event-simulate' in sys.argv and not bpy.app.background
OUT = Path(os.environ.get('ANGELO_QA_DIR') or Path(tempfile.gettempdir(), 'angelo-chat-hit-testing'))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_STATE_DIR=str(OUT / 'state'), ANGELO_CONNECTIONS_DIR=str(OUT / 'accounts'),
    ANGELO_DISABLE_DEFAULT_CHAT='1')
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'scripts/addons_core'))
from angelo_agent import ui, console, chat_view, approval_review, approval_wait, rules_sheet, chat_covers
from angelo_agent.grant_guard import SHIELDED   # Grants a panel on the chat holds (chat_covers.grants_clear_of_covers).
sys.path.insert(0, str(Path(__file__).resolve().parent))  # qa_operator, beside this suite.
import qa_operator  # noqa: E402
from angelo_agent.chat_hit_testing import contains
from angelo_agent.canvas_focus import controls, occlude
sys.path.insert(0, str(Path(__file__).resolve().parent))  # qa_boot, inside the app.
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
import qa_hit

ui._authentication.start = lambda *args, **kwargs: None
type(ui._authentication).start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable('angelo_agent', default_set=False, persistent=False)
ui.connection_available = lambda: True
ui.prepare_controller = lambda: None
bpy.context.preferences.view.show_splash = False
bpy.context.preferences.edit.use_global_undo = True
bpy.context.preferences.filepaths.file_preview_type = 'NONE'
(OUT / 'runtime-temp').mkdir(exist_ok=True)
bpy.context.preferences.filepaths.temporary_directory = str(OUT / 'runtime-temp')
original_pump = ui.pump
state = {'phase': 'boot', 'started': time.monotonic(), 'responses': [], 'dispatches': [], 'done': False}
report = {'checks': {}, 'paid_requests': 0, 'provider_started': False, 'binary': bpy.app.binary_path}
window = controller = handler = None
original_dispatch = chat_view.dispatch_action


def check(name, condition):
    report['checks'][name] = bool(condition)
    assert condition, name


def parts():
    area = next(area for area in window.screen.areas if console.is_chat(area))
    region = next(region for region in area.regions if region.type == 'WINDOW')
    return {'window': window, 'area': area, 'region': region}


def redraw(scroll=None):
    context = parts()
    if scroll is not None:
        chat_view._scroll[(context['area'].session_uid, controller.state['id'])] = scroll
    with bpy.context.temp_override(**context):
        context['area'].tag_redraw()
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
    check('native_renderer_has_no_errors', chat_view.last_error is None)
    return chat_view._views[context['area'].session_uid]


def event(kind, value, x, y):
    context = parts()
    region = context['region']
    px, py = qa_input.chat_point(region, (x, y, 0, 0))   # Canvas points to window pixels, as the chat maps them back.
    data = SimpleNamespace(type=kind, value=value, mouse_x=px, mouse_y=py,
        mouse_prev_y=py, ctrl=False, oskey=False, shift=False, alt=False, unicode='')
    with bpy.context.temp_override(**context):
        return chat_view.ANGELO_OT_chat_input.modal(handler, bpy.context, data)


def review_details_published(call):
    """Whether the canvas would now draw this program's complete expanded Details.

    The chat timer prepares a program's review rows off-draw and publishes its
    Details only once complete (``approval_review.advance_review_layout``); the
    clipping fixture needs the full-height expanded card. Asked with the draw's
    own geometry: ``review_rows`` returns nothing for a layout prepared for other
    geometry or display labels (target labels can arrive after the first preparation).
    """
    context = parts()
    area, region = context['area'], context['region']
    preview, details = approval_review.review_rows(
        call, area.session_uid, *approval_review.canvas_geometry(area, region),
        chat_view._font, chat_view._mono, chat_view.wrap, True)
    return bool(preview) and bool(details)


def click_hit(action):
    view = redraw(0)
    rect, _, value = next(item for item in view['hits'] if item[1] == action)
    x, y = rect[0] + rect[2] / 2, rect[1] + rect[3] / 2
    import qa_input
    if action in qa_input.GRANT_ACTIONS:   # Through the window: C mints its ticket only from a real press.
        from angelo_agent import approval_arming
        qa_input.window_click(window, parts()['region'], rect, action,
                              ready=lambda: approval_arming.view(view).key_armed((action, value)),
                              scale=chat_view.ui_scale())
        return
    from angelo_agent.approval_arming import GRANTS
    if action in GRANTS:   # Aimed, as a person aims (approval_arming): below it while its shield passes, then into it.
        import time
        from angelo_agent import approval_arming
        event('MOUSEMOVE', 'NOTHING', x, rect[1] - 6)
        deadline = time.monotonic() + 10
        while not approval_arming.view(view).key_armed((action, value)) and time.monotonic() < deadline:
            time.sleep(0.02)   # Until its shield has passed (the arming's own signal), capped against a hang.
        event('MOUSEMOVE', 'NOTHING', x, y)
    event('LEFTMOUSE', 'PRESS', x, y)
    event('LEFTMOUSE', 'RELEASE', x, y)


def record_dispatch(context, target, action, value):
    state['dispatches'].append(action)
    return original_dispatch(context, target, action, value)


chat_view.dispatch_action = record_dispatch


def screenshot(name):
    with bpy.context.temp_override(**parts()):
        bpy.ops.screen.screenshot(filepath=str(OUT / name))


def clipping_checks(actions, prefix):
    view = redraw(0)
    original = {action: rect for rect, action, _ in view['hits'] if action in actions}
    check(prefix + '_all_real_controls_visible_at_bottom', set(original) == set(actions))
    center = original[actions[0]]
    x, y = center[0] + center[2] / 2, center[1] + center[3] / 2
    before = len(state['dispatches'])
    event('LEFTMOUSE', 'PRESS', x, y)
    view = redraw(100)
    # The redraw must really have hidden the pressed control before its release
    # is judged: a release on a control still drawn under the pointer is an
    # ordinary click, so a card too short to scroll would make the next check vacuous.
    check(prefix + '_all_hidden_action_hits_are_removed', not any(action in actions for _, action, _ in view['hits']))
    event('LEFTMOUSE', 'RELEASE', x, y)
    check(prefix + '_press_redraw_hidden_release_never_dispatches', len(state['dispatches']) == before)
    for action, rect in original.items():
        x, y = rect[0] + rect[2] / 2, rect[1] + rect[3] / 2 - 100
        check(prefix + '_' + action + '_old_hidden_pixels_overlap_composer', contains(view['composer'], x, y))
        event('LEFTMOUSE', 'PRESS', x, y)
        check(prefix + '_' + action + '_composer_gains_caret_not_action', handler.dragging and handler.pending_click is None)
        event('LEFTMOUSE', 'RELEASE', x, y)
    check(prefix + '_composer_clicks_never_dispatch_hidden_actions', len(state['dispatches']) == before)
    screenshot(prefix + '-fully-hidden-composer.png')
    if prefix == 'approval':
        held_grant_checks(actions, prefix)
        view = without_pointer(40)   # No panel on the chat: every control of the row, grants too, clipped and live.
    else:
        view = redraw(40)
    partial = {action: rect for rect, action, _ in view['hits'] if action in actions}
    check(prefix + '_partial_visible_control_is_clipped', set(partial) == set(actions)
        and all(clipped(view, rect) for rect in partial.values()))
    if prefix == 'preview':
        rect = partial['expand']
        x, y = rect[0] + rect[2] / 2, rect[1] + rect[3] / 2
        event('LEFTMOUSE', 'PRESS', x, y)
        event('LEFTMOUSE', 'RELEASE', x, y)
        check('partial_visible_preview_details_really_dispatches', state['dispatches'][-1] == 'expand')
        redraw(0)
        click_hit('expand')
        view = redraw(40)
    screenshot(prefix + '-clipped-composer.png')
    redraw(0)


def clipped(view, rect):
    """A control cut by the transcript's bottom edge: its visible strip starts there and is shorter than the control."""
    return rect[1] == view['message_viewport'][1] and 0 < rect[3] < 28


def without_pointer(scroll):
    """The frame at ``scroll`` with the approval pointer's pill not drawn: no panel on the chat. A partly hidden action
    row always brings the pill (approval_wait.place: it shows once the row is ``UNDER`` points out of view, and the row
    starts ``BUTTON_Y`` above the card's edge), so only this frame shows grants cut by the edge and still live."""
    real_place, real_draw = approval_wait.place, approval_wait.draw_pointer

    def no_pointer(state, *args, **kwargs):
        result = real_place(state, *args, **kwargs)
        state.pop("approval_pointer", None)
        return result

    approval_wait.place = no_pointer
    approval_wait.draw_pointer = lambda *args, **kwargs: None
    try:
        return redraw(scroll)
    finally:
        approval_wait.place, approval_wait.draw_pointer = real_place, real_draw


def touches(rect, other):
    """Overlap with edges included: a cover owns its edges in both hit tests (canvas_focus.occlude)."""
    return rect[0] <= other[0] + other[2] and other[0] <= rect[0] + rect[2] and rect[1] <= other[1] + other[3] \
        and other[1] <= rect[1] + rect[3]


def padded(rect, by=2):
    """A whole-taking cover's reach: what it touches or edges on within ``by`` points goes (chat_covers.cover)."""
    return rect[0] - by, rect[1] - by, rect[2] + 2 * by, rect[3] + 2 * by


# The approval row, pinned here rather than read from grant_guard.SHIELDED, so a grant dropped from that set fails
# this test instead of turning into a control the test expects to stay live.
GRANTS = ('approve', 'review')   # Approve and Details.
ORDINARY = ('decline',)          # Decline: an ordinary control; a panel that does not cover it leaves it as it was.


def new_covers(view, before):
    return [tuple(rect) for rect, _until in view.get('covers', ()) if tuple(rect) not in before]


def ordinary_cuts(hits, covers):
    """``(taken, cut)``: the ordinary controls (canvas_focus.controls: no disabled, info or inert hit; no grant) that
    ``covers`` take whole and that they cut to strips, as chat_covers.beneath counts them for ``covered_controls``."""
    taken = cut = 0
    for hit in controls(hits):
        if hit[1] in SHIELDED:
            continue
        pieces = [hit]
        for rect in covers:
            pieces = occlude(pieces, rect)
        taken += not pieces
        cut += bool(pieces) and pieces != [hit]
    return taken, cut


def held_grant_checks(actions, prefix):
    """While a panel other than a tooltip is on the chat, no grant (grant_guard.SHIELDED) is a hit anywhere in it
    (chat_covers.grants_clear_of_covers, Codex r9b of the 2.2.0 approval gate): held, never merely clipped away. The
    approval pointer's pill is such a panel; the Rules page is another (held out); a tooltip is not."""
    free = without_pointer(40)   # The same frame with no panel: what each control's visible strip is.
    free_hits, free_held = list(free['hits']), free.get('grants_held')   # The view is redrawn in place: copied.
    free_covers = [tuple(rect) for rect, _until in free.get('covers', ())]
    free_covered = free.get('covered_controls', 0)
    rects = {action: rect for rect, action, _ in free_hits}
    shielded = [hit for hit in free_hits if hit[1] in SHIELDED]
    check(prefix + '_free_frame_shows_its_grants_cut_and_live',
          set(GRANTS) <= SHIELDED and not set(ORDINARY) & SHIELDED and not free_held
          and all(action in rects and clipped(free, rects[action]) for action in GRANTS + ORDINARY)
          and {action for _, action, _ in shielded} == set(GRANTS))
    report.setdefault('held_frames', {})['free'] = {'shielded': [[list(r), a] for r, a, _ in shielded],
                                                    'covered_controls': free_covered}

    view = redraw(40)   # The pill: the row is partly hidden.
    hits = {action: rect for rect, action, _ in view['hits']}
    pill = new_covers(view, free_covers)
    taken, cut = ordinary_cuts(free_hits, pill)
    report['held_frames']['pill'] = {'covered_controls': view.get('covered_controls'), 'covers': [list(r) for r in pill],
                                     'ordinary_taken': taken, 'ordinary_cut': cut}
    # With the pill showing, _draw_approval already withholds Approve (MUST 7, chat_card_draw), so
    # grants_clear_of_covers holds the remaining emitted grant (Details) alongside any ordinary controls taken.
    check(prefix + '_pointer_pill_holds_every_grant', 'approval_reveal' in hits and pill and view.get('grants_held')
          and not any(action in SHIELDED for _, action, _ in view['hits'])
          and cut == 0 and view.get('covered_controls') == free_covered + (len(GRANTS) - 1) + taken)
    check(prefix + '_pointer_pill_leaves_other_controls_clipped',
          all(action in hits and clipped(view, hits[action]) for action in actions if action not in GRANTS)
          and all(tuple(hits.get(action, ())) == tuple(rects[action]) for action in ORDINARY))
    screenshot(prefix + '-held-by-pill.png')

    rules_sheet.open_sheet(free, controller)   # Held out: another panel, the Rules page, with no pill.
    try:
        view = without_pointer(40)
        hits = {action: rect for rect, action, _ in view['hits']}
        reach = [padded(rect) for rect in new_covers(view, free_covers)]
        clear = [action for action in GRANTS if not any(touches(rects[action], near) for near in reach)]
        top = view['message_viewport'][1] + view['message_viewport'][3]
        report['held_frames']['rules'] = {'covered_controls': view.get('covered_controls'),
                                          'padded_covers': [list(r) for r in reach], 'grants_clear_of_it': clear,
                                          'viewport_top': top}
        # The setup's geometry, checked first so a failure names it: the page sits at the transcript's top and the
        # approval row at its bottom, so a grant clears it only in a viewport taller than the page and the row.
        check(prefix + '_rules_page_geometry_leaves_the_row_clear', all(
            near[1] > max(rects[action][1] + rects[action][3] for action in GRANTS) for near in reach))
        check(prefix + '_rules_page_holds_every_grant', rules_sheet.is_open(view) and reach
              and 'approval_reveal' not in hits and any(a.startswith(rules_sheet.PREFIX) for a in hits)
              and view.get('grants_held') and clear
              and not any(action in SHIELDED for _, action, _ in view['hits']))
        check(prefix + '_rules_page_leaves_controls_it_does_not_cover', all(
            action in hits or any(touches(rect, near) for near in reach)
            for rect, action, _ in free_hits if action in actions and action not in GRANTS))
        screenshot(prefix + '-held-by-rules-page.png')
    finally:
        rules_sheet.close_sheet(view, controller)

    # A tooltip is no panel: with one painted (the attach button's, the pointer resting on it) and no pill, every
    # grant it does not paint over is a hit.
    attach = rects['attach']
    event('MOUSEMOVE', 'NOTHING', attach[0] + attach[2] / 2, attach[1] + attach[3] / 2)
    deadline, view = time.monotonic() + 5, None
    while time.monotonic() < deadline:
        view = without_pointer(40)
        if view.get('tip_rect'):
            break
        time.sleep(0.1)
    tip = view.get('tip_rect')
    owner = (view.get('hover') or (None,))[0]
    hits = {action: rect for rect, action, _ in view['hits']}
    inert = [tuple(rect) for rect, action, _ in view['hits'] if action == 'inert']
    # The tooltip is a cover of this frame (chat_cover_input.after_canvas): its own inert hit is there, a grant it
    # touches (edges included, as canvas_focus.occlude owns them) is gone, and a grant clear of it by more than a device
    # pixel at any scale (two layout points) keeps the rectangle it had with no panel. One in between is not judged.
    touched = [action for action in GRANTS if tip and touches(rects[action], tip)]
    outside = [action for action in GRANTS if tip and not touches(rects[action], padded(tip))]
    report['held_frames']['tooltip'] = {'tip_rect': list(tip) if tip else None, 'owner': owner,
                                        'grants_touched': touched, 'grants_outside': outside}
    # A live cover of this frame (chat_covers.live): the input gate and the device-pixel filter use it, so a wheel or
    # a press on the painted tooltip reaches nothing beneath it.
    live = [tuple(rect) for rect in chat_covers.live(view)]
    report['held_frames']['tooltip']['live_cover'] = bool(tip) and tuple(tip) in live
    check(prefix + '_a_tooltip_holds_no_grant', bool(tip) and owner == 'attach' and not view.get('grants_held')
          and tuple(tip) in inert and tuple(tip) in live
          and chat_covers.at(view, tip[0] + tip[2] / 2, tip[1] + tip[3] / 2) and outside
          and all(tuple(hits.get(action, ())) == tuple(rects[action]) for action in outside))
    check(prefix + '_a_tooltip_covers_the_grant_it_touches', all(action not in hits for action in touched))
    screenshot(prefix + '-tooltip-holds-nothing.png')
    event('MOUSEMOVE', 'NOTHING', attach[0] + attach[2] / 2, attach[1] + 400)   # Off the tooltip's control.


def finish(error=None):
    state['done'] = True
    report.update(success=error is None, error=error, phase=state['phase'], dispatches=state['dispatches'],
        provider_started=any(item.provider is not None for item in ui._controllers.values()),
        retained_stage_main_ids=[scene.name for scene in bpy.data.scenes if scene.name.startswith('.Angelo')])
    log = Path(os.environ.get('ANGELO_QA_LOG', str(OUT) + '.log'))
    if log.is_file() and any(marker in log.read_text(errors='replace') for marker in ('BLI_assert failed', 'Segmentation fault')):
        report.update(success=False, error='Native assertion/segmentation failure')
    (OUT / 'chat-hit-testing.json').write_text(json.dumps(report, indent=2))
    print('ANGELO_CHAT_HIT_TESTING', json.dumps(report), flush=True)
    bpy.ops.wm.quit_blender()
    return None


def pump():
    if state['done']:
        return None
    original_pump()
    return .1


def tick():
    global window, controller, handler
    try:
        if time.monotonic() - state['started'] > 100:
            raise RuntimeError('Native hit-testing fixture timed out')
        if state['phase'] == 'boot':
            if not qa_boot.started():   # Never dock or switch while Angelo's start-up still moves the layout.
                return .1
            window = bpy.context.window_manager.windows[0]
            bpy.ops.wm.save_as_mainfile(filepath=str(OUT / 'factory.blend'), check_existing=False)
            bpy.ops.angelo.open_chat(side='RIGHT')
            state['phase'] = 'layout'
            return .5
        if not qa_boot.started():
            return .05
        context = parts()
        if state['phase'] == 'layout':
            controller = ui.get_controller()
            controller.refresh_models = lambda *args, **kwargs: None
            controller.state['messages'] = []
            controller.state['options']['approval'] = 'ASK'
            controller.request_checkpoint = ui.capture_checkpoint(controller)['id']
            controller.busy = True
            arguments = {'mode': 'PREVIEW', 'read_set': [], 'write_set': [],
                'operations': [{'kind': 'create_primitive', 'target': None, 'parameters': {
                    'primitive': 'CUBE', 'name': 'Hit fixture cube ' + str(index), 'alias': 'cube_' + str(index)}} for index in range(32)],
                'expected_checks': [{'kind': 'object_name', 'target': '$cube_' + str(index),
                    'expected': 'Hit fixture cube ' + str(index)} for index in range(32)]}
            controller.request_tool('clipped-program', 'angelo_scene_program', arguments, state['responses'].append)
            with bpy.context.temp_override(**context):
                console.render(bpy.context, force=True)
                context['area'].spaces.active.history[-1].body = 'A hidden button must not discard my stage.'
            handler = qa_operator.stand_in(chat_view.ANGELO_OT_chat_input, window_pointer=window.session_uid,
                                           focused_area=context['area'].session_uid, session=controller.state['id'],
                                           selected_all=False, anchor=None, dragging=False, pending_click=None)
            bpy.app.timers.unregister(original_pump)
            bpy.app.timers.register(pump, first_interval=.1, persistent=True)
            state['phase'] = 'approval'
        elif state['phase'] == 'approval' and next(iter(controller.pending.values())).approval:
            call = next(iter(controller.pending.values()))
            redraw()['expanded'].add(('approval', call.id))
            state['phase'] = 'approval_details'
        elif state['phase'] == 'approval_details' and review_details_published(next(iter(controller.pending.values()))):
            call = next(iter(controller.pending.values()))
            clipping_checks(('approve', 'decline', 'review'), 'approval')
            check('clipped_approval_still_pending_and_document_unchanged', call.approval and not any(obj.name.startswith('Hit fixture') for obj in bpy.data.objects))
            click_hit('approve')
            state['phase'] = 'preview'
        elif state['phase'] == 'preview' and state['responses']:
            result = state['responses'][-1]
            check('real_native_job_returns_retained_long_preview', result.get('status') == 'preview' and len(result['delta']['added']) == 32)
            controller.busy = False
            controller.pump_events()
            # The card's plain summary is short by design: open its exact Details so the card is taller than the
            # chat and scrolling really hides the controls (a card too short to scroll makes the checks vacuous).
            redraw()['expanded'].add(('native_preview', controller.native_previews()[0]['preview_id']))
            clipping_checks(('accept_native_preview', 'discard_native_preview', 'expand'), 'preview')
            check('composer_input_preserves_actual_retained_stage', bool(controller.native_previews()))
            view = redraw(0)
            rect = next(rect for rect, action, _ in view['hits'] if action == 'discard_native_preview')
            x, y = rect[0] + rect[2] / 2, rect[1] + rect[3] / 2
            before = len(state['dispatches'])
            event('LEFTMOUSE', 'PRESS', x, y)
            event('WHEELUPMOUSE', 'PRESS', x, y)
            event('LEFTMOUSE', 'RELEASE', x, y)
            check('wheel_during_press_cancels_pending_native_action', len(state['dispatches']) == before and bool(controller.native_previews()))
            click_hit('discard_native_preview')
            check('visible_discard_control_really_frees_stage', not controller.native_previews())
            check('no_live_geometry_or_provider_was_created', not any(obj.name.startswith('Hit fixture') for obj in bpy.data.objects) and controller.provider is None)
            screenshot('visible-discard-completed.png')
            return finish()
        return .05
    except Exception:
        return finish(traceback.format_exc())


import qa_input  # noqa: E402  (a click through the window lands first: qa_input.after_clicks)
bpy.app.timers.register(qa_input.after_clicks(tick), first_interval=.3, persistent=True)
