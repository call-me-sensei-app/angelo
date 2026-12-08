# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unbilled native GUI evidence for complete, cooperative approval reviews.

Use a disposable GUI app/profile with --factory-startup --enable-event-simulate
--disable-autoexec. This fixture never focuses another window, starts a provider,
or stages its display-only large programs. Real chat draw handlers, GPU pixels,
BLF calls, locale preferences and the canvas preparation timer run on the main
thread. Measured timer slices are not promises about native font-call latency.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).
from qa_person import as_person  # noqa: E402  The person's own action (C's harness scope).

import copy
import hashlib
import inspect
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import traceback
from collections import defaultdict
from functools import partial
from types import SimpleNamespace
from unittest.mock import patch

import addon_utils
import blf
import bpy
import gpu

assert '--factory-startup' in sys.argv and '--enable-event-simulate' in sys.argv and not bpy.app.background
ROOT = Path(__file__).resolve().parents[3]
OUT = Path(os.environ.get('ANGELO_QA_DIR') or Path(tempfile.gettempdir(), 'angelo-complete-review-ui'))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_DISABLE_DEFAULT_CHAT='1', ANGELO_DISABLE_INTRO='1',
                  ANGELO_STATE_DIR=str(OUT / 'state'), ANGELO_CONNECTIONS_DIR=str(OUT / 'accounts'))
sys.path.insert(0, str(ROOT / 'scripts/addons_core'))
from angelo_agent import (approval_review, approvals, agent_workspace_ui, canvas_rtl, canvas_wrap,
                          chat_card_draw, chat_view, console, grant_guard, native_programs, program_checks, rtl_isolate, rtl_text, ui,
                          ui_text)  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))  # qa_operator, beside this suite.
import qa_operator  # noqa: E402
from angelo_agent.blender_tools import BlenderExecutor  # noqa: E402
from angelo_agent.program_context import ProgramBinding  # noqa: E402
from angelo_agent.program_material_obligations import GUARD  # noqa: E402
from angelo_agent.program_spec import validate_program  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))  # qa_boot, inside the app.
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
import qa_hit
import qa_look
import qa_text_draws  # noqa: E402

qa_text_draws.track()   # The GPU scissor followed from the first draw (card text probes).

report = {'checks': {}, 'cases': {}, 'screenshots': [], 'paid_requests': 0, 'success': False,
          'binary': bpy.app.binary_path, 'version': bpy.app.version_string,
          'scope': 'real GUI/font/timer review; large programs are display-only and never execute',
          'timing_limit': '4 ms requested cooperative work; one font/shaping/control step may exceed it',
          'timing_trials_per_workload_and_text_width': 5,
          'baseline_oracle': 'previous whole-paragraph binary search with real BLF, ordinary cases only',
          'timing_instrumentation': 'Python wrappers observe draw, BLF, shaping and timer calls; snapshot timings include instrumentation'}
state = {'phase': 'boot', 'started': time.monotonic(), 'done': False, 'tag': None,
         'in_draw': False, 'draw_text': [], 'last_draw_text': [], 'cold_slices': defaultdict(list),
         'draws': defaultdict(list), 'font': {}, 'heavy_draw_calls': defaultdict(int), 'responses': [],
         'in_consent': False, 'consent': {'regions': 0, 'digests': 0}}
window = controller = handler = steps = None
capture_request = None
originals = []


def check(name, condition):
    report['checks'][name] = bool(condition)
    assert condition, name


def encoded(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':'))


def scene_signature():
    return [{'name': obj.name, 'type': obj.type, 'location': list(obj.location), 'scale': list(obj.scale),
             'rotation': list(obj.rotation_euler),
             'coordinates': [list(vertex.co) for vertex in obj.data.vertices] if obj.type == 'MESH' else None}
            for obj in sorted(window.scene.objects, key=lambda obj: obj.name)]


def wrap_function(module, name, wrapper):
    original = getattr(module, name)
    wrapped = wrapper(original)
    # A wrapper that restates the product's parameters goes stale when the product adds one, and then raises inside a
    # draw or timer callback, where it surfaces only as a bounded wait timing out (advance_review_layout's scale=,
    # b6edc4dae33). Refuse such a wrapper here, before anything is drawn.
    missing = accepts_every_parameter(wrapped, original)
    assert not missing, '%s.%s wrapper does not accept %s' % (module.__name__, name, missing)
    originals.append((module, name, original))
    setattr(module, name, wrapped)


def accepts_every_parameter(wrapped, original):
    """The ways of calling ``original`` that ``wrapped`` would refuse: each is bound against both signatures
    (``Signature.bind``) in the shapes a caller uses: only the required arguments, every argument by position, the
    required ones by position and the rest by keyword, and every argument by keyword where it may be (the review of
    a8e4be4adc2: a wrapper f(a, b) passed for f(a, b=0), and reordered parameters passed). Empty when it takes them all;
    a C function with no text signature (blf) has nothing to compare, its wrappers take *args."""
    try:
        taken, offered = inspect.signature(wrapped), inspect.signature(original)
    except (TypeError, ValueError):
        return []
    P = inspect.Parameter
    params = [p for p in offered.parameters.values() if p.kind not in (P.VAR_POSITIONAL, P.VAR_KEYWORD)]
    positional = [p for p in params if p.kind in (P.POSITIONAL_ONLY, P.POSITIONAL_OR_KEYWORD)]
    keyword_only = [p for p in params if p.kind == P.KEYWORD_ONLY]
    needed = [p for p in positional if p.default is P.empty]
    shapes = [([p.name for p in needed], [p.name for p in keyword_only if p.default is P.empty]),
              ([p.name for p in positional], [p.name for p in keyword_only]),
              ([p.name for p in needed], [p.name for p in positional[len(needed):]] + [p.name for p in keyword_only])]
    by_keyword = [p.name for p in positional if p.kind == P.POSITIONAL_OR_KEYWORD] + [p.name for p in keyword_only]
    leading = [p.name for p in positional if p.kind == P.POSITIONAL_ONLY]
    shapes.append((leading, by_keyword))
    for cut in range(len(positional) + 1):   # Every positional prefix, the rest by keyword (f(1, b=2) for f(a, b, c=0)).
        rest = positional[cut:]
        if all(p.kind == P.POSITIONAL_OR_KEYWORD for p in rest):
            shapes.append(([p.name for p in positional[:cut]], [p.name for p in rest if p.default is P.empty]
                           + [p.name for p in keyword_only if p.default is P.empty]))
    if any(p.kind == P.VAR_POSITIONAL for p in offered.parameters.values()):
        shapes.append(([p.name for p in positional] + ["*extra"], []))
    if any(p.kind == P.VAR_KEYWORD for p in offered.parameters.values()):
        shapes.append(([p.name for p in needed], ["**extra"]))
    refused = []
    for args, kwargs in shapes:
        call_args, call_kwargs = [object() for _ in args], {name.lstrip("*"): object() for name in kwargs}
        try:
            offered.bind(*call_args, **call_kwargs)
        except TypeError:
            continue   # Not a call the original takes either.
        try:
            taken.bind(*call_args, **call_kwargs)
        except TypeError as error:
            refused.append("%s / %s: %s" % (args, kwargs, error))
    return refused

def expensive(label):
    def decorate(original):
        def counted(*args, **kwargs):
            if state['in_draw'] and not state['in_consent']:
                state['heavy_draw_calls'][label] += 1
            return original(*args, **kwargs)
        return counted
    return decorate


# The grant guard's own cost at a draw (grant_guard.canvas_regions): each control drawn, and the one with keyboard
# focus, becomes a C consent region ticketed by a digest of that control's own value (a call id, a row key). Those
# hashes are not the review's derivation, so they are counted apart, and held to one per control the draw registered.
def consent_regions(original):
    def registered(window, region, surface, hits, *args, **kwargs):
        if state['in_draw']:
            state['consent']['regions'] += min(len(hits), grant_guard.MAX_REGIONS) + 1   # + the focus.
        return original(window, region, surface, hits, *args, **kwargs)
    return registered


def consent_digest(original):
    def digest(value):
        if not state['in_draw']:
            return original(value)
        state['consent']['digests'] += 1
        state['in_consent'] = True
        try:
            return original(value)
        finally:
            state['in_consent'] = False
    return digest


def guard_cost_per_control(name, before):
    """The draws since ``before`` hashed no more consent values than the controls they registered."""
    regions, digests = (state['consent'][key] - before[key] for key in ('regions', 'digests'))
    check(name + '_guard_hashes_one_value_per_drawn_control', digests <= regions)


def measured_font(label):
    def decorate(original):
        def measured(*args, **kwargs):
            if state['tag'] is None:
                return original(*args, **kwargs)
            assert threading.current_thread() is threading.main_thread()
            started = time.perf_counter()
            try:
                return original(*args, **kwargs)
            finally:
                elapsed = (time.perf_counter() - started) * 1000
                key = state['tag'] + '/' + label
                record = state['font'].setdefault(key, {'calls': 0, 'total_ms': 0., 'max_ms': 0., 'max_input_chars': 0})
                record['calls'] += 1
                record['total_ms'] += elapsed
                record['max_ms'] = max(record['max_ms'], elapsed)
                record['max_input_chars'] = max(record['max_input_chars'],
                                                max((len(arg) for arg in args if isinstance(arg, str)), default=0))
        return measured
    return decorate


def measured_draw(original):
    def drawn():
        is_chat = bpy.context.area is not None and console.is_chat(bpy.context.area)
        if not is_chat:
            return original()
        state['in_draw'], state['draw_text'] = True, []
        started = time.perf_counter()
        try:
            return original()
        finally:
            state['in_draw'] = False
            state['last_draw_text'] = state['draw_text']
            if state['tag']:
                state['draws'][state['tag']].append({'ms': (time.perf_counter() - started) * 1000,
                                                   'text_rows': len(state['draw_text'])})
    return drawn


def recorded_text(original):
    def draw_text(value, x, y, *args, **kwargs):
        if state['in_draw']:
            state['draw_text'].append({'value': value, 'y': y})
        return original(value, x, y, *args, **kwargs)
    return draw_text


def measured_advance(original):
    def advance(call, owner, width, size, font, mono, iter_wrap, deadline, *args, **kwargs):
        started = time.perf_counter()
        requested_ms = max(0., (deadline - time.monotonic()) * 1000)
        result = original(call, owner, width, size, font, mono, iter_wrap, deadline, *args, **kwargs)
        review = getattr(call, '_approval_review', None)
        layout = review.layouts.get(owner) if review else None
        if state['tag']:
            state['cold_slices'][state['tag']].append({
                'ms': (time.perf_counter() - started) * 1000, 'requested_ms': requested_ms,
                'pending': bool(result), 'published_summary_rows': len(layout.preview) if layout else 0,
                'published_detail_rows': len(layout.details) if layout else 0})
        if layout is not None and layout.iterator is not None:
            assert not layout.details, 'An unfinished detail prefix was advertised as complete'
        return result
    return advance


# Instrument before registration: Blender stores the actual callback object.
wrap_function(chat_view, 'draw', measured_draw)
wrap_function(chat_view, 'text', recorded_text)
wrap_function(approval_review, 'advance_review_layout', measured_advance)
for module, name in ((program_checks, 'required_checks'), (program_checks, 'checks_digest'),
                     (program_checks, 'resolve_obligations'), (approvals, '_review_obligations'),
                     (program_checks.FrozenObligations, 'checks'), (program_checks.FrozenObligations, 'facts'),
                     (program_checks.FrozenObligations, 'effects'), (program_checks.FrozenObligations, 'unknowns'),
                     (approval_review, 'prepare_review'), (approval_review, '_review_arguments'),
                     (approval_review, '_immutable'), (approvals, 'approval_details'),
                     (agent_workspace_ui, 'iter_control_lines'), (copy, 'deepcopy'), (hashlib, 'sha256')):
    wrap_function(module, name, expensive(module.__name__ + '.' + name))
wrap_function(grant_guard, 'canvas_regions', consent_regions)
wrap_function(grant_guard, 'value_digest', consent_digest)
wrap_function(blf, 'dimensions', measured_font('blf.dimensions'))
wrap_function(chat_card_draw, 'title_rows', measured_font('chat_card_draw.title_rows'))
for name in ('to_visual', 'to_logical', 'is_visual'):
    wrap_function(rtl_text, name, measured_font('rtl_text.' + name))

ui._authentication.start = lambda *args, **kwargs: None
type(ui._authentication).start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable('angelo_agent', default_set=False, persistent=False)
ui.connection_available = lambda: True
ui.prepare_controller = lambda: None
bpy.context.preferences.view.show_splash = False
bpy.context.preferences.use_preferences_save = False
bpy.context.preferences.edit.use_global_undo = True
bpy.context.preferences.filepaths.file_preview_type = 'NONE'
(OUT / 'runtime-temp').mkdir(exist_ok=True)
bpy.context.preferences.filepaths.temporary_directory = str(OUT / 'runtime-temp')


def parts():
    area = next(area for area in window.screen.areas if console.is_chat(area))
    return {'window': window, 'area': area, 'region': next(region for region in area.regions if region.type == 'WINDOW')}


def geometry():
    context = parts()
    area, region = context['area'], context['region']
    return (area.session_uid, *approval_review.canvas_geometry(area, region))   # As the canvas timer prepares.


def redraw():
    with bpy.context.temp_override(**parts()):
        bpy.context.area.tag_redraw()
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=1)
    check('actual_canvas_draw_has_no_error', chat_view.last_error is None)


def capture_canvas():
    request = capture_request
    if request is None or bpy.context.area.session_uid != request['area']:
        return
    width, height = bpy.context.region.width, bpy.context.region.height
    pixels = gpu.state.active_framebuffer_get().read_color(0, 0, width, height, 4, 0, 'UBYTE')
    pixels.dimensions = width * height * 4
    request.update(width=width, height=height, pixels=[value / 255 for value in pixels])


capture_handler = bpy.types.SpaceConsole.draw_handler_add(capture_canvas, (), 'WINDOW', 'POST_PIXEL')


def capture(name):
    global capture_request
    capture_request = {'area': parts()['area'].session_uid}
    redraw()
    request, capture_request = capture_request, None
    assert 'pixels' in request, 'No actual native chat framebuffer was captured'
    image = bpy.data.images.new('Disposable complete review capture', width=request['width'], height=request['height'], alpha=True)
    try:
        image.colorspace_settings.name = 'Non-Color'
        image.pixels.foreach_set(request['pixels'])
        path = OUT / name
        image.filepath_raw, image.file_format = str(path), 'PNG'
        image.save()
        report['screenshots'].append(str(path))
    finally:
        bpy.data.images.remove(image)


def event(kind, value='PRESS', x=40, y=40):
    """Direct handler probe for bounded scroll geometry, not native event delivery."""
    context = parts()
    from qa_input import chat_point   # The chat's points as window pixels (its scale, right to left mirrored).
    px, py = chat_point(context['region'], (x, y, 0, 0))   # A point on the chat's canvas, in its points.
    data = SimpleNamespace(type=kind, value=value, mouse_x=px, mouse_y=py,
                           mouse_prev_y=py, ctrl=False, oskey=False, shift=False, alt=False, unicode='')
    with bpy.context.temp_override(**context):
        return chat_view.ANGELO_OT_chat_input.modal(handler, bpy.context, data)


def native_event(kind, value, x, y):
    from qa_input import chat_point   # The chat's points as window pixels (its scale, right to left mirrored).
    px, py = chat_point(parts()['region'], (x, y, 0, 0))   # A point on the chat's canvas, in its points.
    window.event_simulate(type=kind, value=value, x=px, y=py)


def hit(action, call, below=False):
    """A control's centre in region pixels (``below``: just under it instead): its hit is laid out in the chat's
    unscaled units, left to right; the chat maps a pointer back the same way (``chat_view``: ``pointer_x(x) /
    ui_scale``)."""
    view = chat_view._views[parts()['area'].session_uid]
    rect = next(rect for rect, found, argument in view['hits'] if found == action and argument == call.id)
    scale = chat_view.ui_scale()
    x = canvas_rtl.pointer_x((rect[0] + rect[2] / 2) * scale, parts()['region'].width)
    return x, (rect[1] - 6 if below else rect[1] + rect[3] / 2) * scale


def press_approve(call):
    """A person's press on Approve (``approval_arming``, 2.0.0, as ``qa_input.aim``): the pointer waits just below it
    while the card's shield passes, then moves into it and presses; a window that lost focus first takes the press
    that brings it forward, below the card. Yields while it waits; returns where it pressed, for the release."""
    from angelo_agent import approval_arming
    from angelo_agent.approval_wait import SHIELD_SECONDS
    x, under = hit('approve', call, below=True)
    if approval_arming.window_state(window.session_uid)[1]:   # C's record: it lost focus, no press since.
        for kind, value in (('MOUSEMOVE', 'NOTHING'), ('LEFTMOUSE', 'PRESS'), ('LEFTMOUSE', 'RELEASE')):
            native_event(kind, value, x, under)
    native_event('MOUSEMOVE', 'NOTHING', x, under)
    yield SHIELD_SECONDS + .1
    x, y = hit('approve', call)
    native_event('MOUSEMOVE', 'NOTHING', x, y)
    native_event('LEFTMOUSE', 'PRESS', x, y)
    yield .08
    return x, y


def operation(kind, target=None, **parameters):
    return {'kind': kind, 'target': target, 'parameters': parameters}


def ordinary():
    return validate_program({'mode': 'APPLY', 'operations': [operation(
        'create_primitive', primitive='CUBE', name='Review ordinary cube', alias='cube')], 'expected_checks': []})


def largest_material():
    handles = ['scn:' + 'a' * 32 + ':' + str(index + 1) for index in range(63)]
    return validate_program({'mode': 'APPLY',
        'write_set': [{'handle': handle, 'revision': 'b' * 64} for handle in handles],
        'operations': [operation('material_principled', handles[index],
                                name='Review material %02d' % index if index < 31 else 'LAST_REQUIRED_MATERIAL',
                                also=handles[32:]) for index in range(32)],
        'expected_checks': [{'kind': 'object_count', 'minimum': 0, 'maximum': 100 + index} for index in range(32)]})


def text_program(value, *, large=False):
    handle = 'scn:' + 'a' * 32 + ':1'
    edits = [{'op': 'set', 'node': 'Node %02d' % index,
              'settings': {'setting_%02d' % setting: value for setting in range(31 if large else 1)}}
             for index in range(32 if large else 1)]
    if large:
        edits[-1]['settings']['setting_30'] = 'LAST_REQUIRED_VALUE' + 'x' * (1024 - len('LAST_REQUIRED_VALUE'))
    return validate_program({'mode': 'APPLY', 'write_set': [{'handle': handle, 'revision': 'b' * 64}],
        'operations': [operation('node_edit', handle, material='Review Material', edits=edits)], 'expected_checks': []})


def fixture_facts(arguments):
    """Fixture-owned slot identities, never observations of the artist's scene.

    The 63-owner material workload starts with empty slots. The node workload
    explicitly starts with a separate Review Material on each referenced owner;
    names do not establish sharing. Native staging remains disabled throughout.
    """
    handles = list(dict.fromkeys(entry['handle'] for field in ('read_set', 'write_set')
                                for entry in arguments.get(field, [])))
    node_owners = {operation['target'] for operation in arguments['operations']
                   if operation['kind'] == 'node_edit' and operation['parameters'].get('material') == 'Review Material'}
    owners, resources = [], {}
    for index, target in enumerate(handles):
        slots = []
        if target in node_owners:
            token = 'live:%d' % (100 + index)
            resources[token] = {'uid': 100 + index, 'name': 'Review Material', 'principled': 'Principled BSDF',
                                'groups': {}, 'sharing': {target: {'others': 0, 'data_shared': False,
                                'outside': False, 'users_digest': 'complete-review-fixture'}}}
            slots = [{'slot': 0, 'resource': token, 'name': 'Review Material', 'link': 'OBJECT'}]
        owners.append({'target': target, 'slot_count': len(slots), 'slots': slots})
    return {'owners': owners, 'resources': resources}


def binding(arguments):
    # Only the host's resolver creates the private bundle. None of these facts
    # are public arguments or permission to stage a synthetic native target.
    bundle = program_checks.resolve_obligations(arguments, fixture_facts(arguments))
    return ProgramBinding(0, 'display-only-fixture', (1, 0), 'display-only-view', (), None,
                          bundle.checks_digest, bundle)


def mount(arguments, label):
    controller.cancel_tools('GUI fixture replaces display-only request', persist=False)
    controller.busy, controller.cancelled = True, False
    controller.state['messages'] = []
    controller.state['options']['approval'] = 'ASK'
    controller.request_tool(label, 'angelo_scene_program', arguments, state['responses'].append, enqueue=False)
    call = controller.pending[controller.state['id'] + '/' + label]
    call.expires = time.monotonic() + 1200
    started = time.perf_counter()
    call.precondition = approval_review.prepare_review(call, binding(call.arguments))
    prepared_ms = (time.perf_counter() - started) * 1000
    call.approval = True
    controller.version += 1
    view = chat_view._views.setdefault(parts()['area'].session_uid, {})
    view['expanded'] = set()
    chat_view._scroll[(parts()['area'].session_uid, controller.state['id'])] = 0
    before, consent = dict(state['heavy_draw_calls']), dict(state['consent'])
    redraw()
    check(label + '_first_draw_does_not_build_review', before == dict(state['heavy_draw_calls']))
    guard_cost_per_control(label + '_first_draw', consent)
    return call, prepared_ms


def layout_for(call):
    review = getattr(call, '_approval_review', None)
    return review.layouts.get(parts()['area'].session_uid) if review else None


def wait_layout(call):
    started = time.monotonic()
    while True:
        layout = layout_for(call)
        owner, width, size = geometry()
        rows = approval_review.review_rows(call, owner, width, size, chat_view._font, chat_view._mono, chat_view.wrap, True)
        # A layout for older display labels still draws its kept rows: wait for the current one.
        if (layout is not None and layout.iterator is None and rows[0] and rows[1]
                and layout.labels_source is getattr(call, 'target_labels', None)):
            check(state['tag'] + '_summary_and_all_details_published', bool(layout.preview) and bool(layout.details))
            return layout
        assert time.monotonic() - started < 180, 'One bounded review layout did not finish'
        yield .01


def old_wrap(value, width, size, font):
    """Pre-change whole-paragraph binary search, using actual native BLF metrics.

    Only ordinary cases use this intentionally expensive baseline. Long-control
    tests separately compare whole and incremental current-engine assembly.
    Measured as the chat draws (``chat_view.measure``): rasterised at the size
    times the UI scale, then scaled back. At the unscaled size the advances
    round differently, so off scale 1 the oracle wrapped other rows than the
    text the chat draws.
    """
    from angelo_agent import text_layout
    scale = chat_view.ui_scale()
    rtl = canvas_rtl.has_rtl(value)
    output, offset = [], 0
    for paragraph in value.split('\n'):
        remaining = rtl_text.to_logical(paragraph) if rtl and rtl_text.is_visual(paragraph) else paragraph
        if not remaining:
            output.append(('', offset))
        while remaining:
            low, high = 1, len(remaining)
            while low < high:
                middle = (low + high + 1) // 2
                candidate = rtl_text.to_visual(remaining[:middle]) if rtl else remaining[:middle]
                blf.size(font, size * scale)
                if blf.dimensions(font, candidate)[0] / scale <= width:
                    low = middle
                else:
                    high = middle - 1
            cut = low if rtl else text_layout.line_break(remaining, low)
            if rtl and cut < len(remaining):
                space = remaining.rfind(' ', 0, cut + 1)
                if space > 0:
                    cut = space + 1
            output.append((rtl_text.to_visual(remaining[:cut].rstrip()) if rtl else remaining[:cut], offset))
            offset += cut
            remaining = remaining[cut:]
        offset += 1
    return tuple(output)


def full_controls(call, layout, *, parity=False, baseline=False):
    args = approval_review.review_arguments(call)
    assert_bound_display(call, args)
    message = approvals.approval_message(call.name, args, target_labels=getattr(call, 'target_labels', None))
    text = approvals.approval_details(call.name, args, target_labels=getattr(call, 'target_labels', None))
    title = layout.summary.title
    lines = approval_review._detail_lines(call.name, args, getattr(call, 'target_labels', None), message, title)
    generated = '\n'.join(title.value if line is title else line for line in lines)
    check(state['tag'] + '_all_control_bytes_match_existing_formatter', generated == text)
    if any(GUARD in row for row in call.precondition.obligations.checks()):
        labels = [agent_workspace_ui.readable_label(key) for key in ('Material identity', 'Selected slot')]  # In the UI language.
        check(state['tag'] + '_semantic_guard_labels_visible', all(label in text for label in labels))
    owner, width, size = geometry()
    rows = approval_review.review_rows(call, owner, width, size, chat_view._font, chat_view._mono, chat_view.wrap, True)
    check(state['tag'] + '_published_rows_are_same_immutable_layout', rows[0] is layout.preview and rows[1] is layout.details)
    if parity:
        tag = state['tag']
        state['tag'] = tag + '_parity_oracle'
        font = chat_card_draw.detail_font()
        expected = old_wrap(text, width, size - 1, font) if baseline else tuple(
            canvas_wrap.iter_wrap(text, width, size - 1, font, scale=chat_view.ui_scale()))
        state['tag'] = tag
        check(tag + ('_native_font_baseline_wrap_parity' if baseline else '_whole_vs_incremental_visual_assembly'),
              [row[0].rstrip() for row in expected] == [row[0].rstrip() for row in layout.details])
    elif not canvas_rtl.has_rtl(text):
        cursor = 0
        for value, offset in layout.details:
            assert text[offset:offset + len(value)] == value, 'A prepared row changed a control'
            assert not text[cursor:offset].strip('\n'), 'A control was skipped between rows'
            cursor = offset + len(value)
        check(state['tag'] + '_every_control_character_covered', not text[cursor:].strip('\n'))
    return text


def assert_bound_display(call, displayed):
    """Compare every ordered predicate without treating its private token as UI."""
    bundle = call.precondition.obligations
    bundle.assert_integrity(call.arguments)
    original, shown = bundle.checks(), displayed['expected_checks']
    check(state['tag'] + '_public_arguments_unchanged_in_display',
          {key: value for key, value in displayed.items() if key in call.arguments and key != 'expected_checks'} ==
          {key: value for key, value in call.arguments.items() if key != 'expected_checks'})
    check(state['tag'] + '_complete_ordered_public_obligations',
          [{key: value for key, value in row.items() if key != GUARD} for row in original] ==
          [{key: value for key, value in row.items() if key != 'material_identity'} for row in shown])
    facts, effects = bundle.facts(), bundle.effects()
    selected, semantic = {}, True
    for actual, visible in zip(original, shown):
        guard = actual.get(GUARD)
        if guard is None:
            continue
        identity = visible.get('material_identity', {})
        peer = selected.setdefault(guard['resource'], {'target': actual['target'], 'slot': guard['slot']})
        semantic &= identity.get('selected_slot') == guard['slot'] and any(
            field in identity for field in ('original_material', 'created_by', 'copied_by', 'isolated_by'))
        if 'original_material' in identity:
            semantic &= any(slot['resource'] == guard['resource'] and identity['original_material'] ==
                            {'target': owner['target'], 'slot': slot['slot']}
                            for owner in facts.get('owners', []) for slot in owner['slots'])
        for label, mode in (('created_by', 'create'), ('copied_by', 'copy'), ('isolated_by', 'isolate')):
            if label in identity:
                semantic &= any(effect['resource'] == guard['resource'] and effect['mode'] == mode and
                                identity[label] == {'step': effect['operation'] + 1,
                                                    'target': effect['target'], 'slot': effect['slot']}
                                for effect in effects)
        if peer != {'target': actual['target'], 'slot': guard['slot']}:
            semantic &= identity.get('same_material_as') == peer
    check(state['tag'] + '_every_private_guard_has_semantic_identity', semantic)
    check(state['tag'] + '_review_digest_matches_exact_bound_bundle', call._approval_review.checks_digest == bundle.checks_digest)
    check(state['tag'] + '_complete_ordered_material_effects',
          [{key: row[key] for key in ('step', 'target', 'slot', 'action')} for row in displayed.get('material_effects', [])] ==
          [{'step': row['operation'] + 1, 'target': row['target'], 'slot': row['slot'], 'action': row['mode']} for row in effects])
    tokens = set(facts.get('resources', {})) | {row['resource'] for row in effects}
    text = encoded(displayed)
    check(state['tag'] + '_private_resource_tokens_not_exposed', GUARD not in text and not any(token in text for token in tokens))
    check(state['tag'] + '_all_unverified_reasons_and_affected_controls', displayed.get('unverified_effects', []) == [
        {'step': row['operation'] + 1, 'root': row['root'], 'reason': row['reason'].replace('_', ' '), 'affected': row['affected']}
        for row in bundle.unknowns()])


def warm_draws(call, expanded, repetitions=5):
    view = chat_view._views[parts()['area'].session_uid]
    view['expanded'] = {('approval', call.id)} if expanded else set()
    before, consent = dict(state['heavy_draw_calls']), dict(state['consent'])
    start = len(state['draws'][state['tag']])
    for _ in range(repetitions):
        redraw()
    samples = state['draws'][state['tag']][start:]
    suffix = '_expanded' if expanded else '_collapsed'
    check(state['tag'] + suffix + '_real_draws_measured', len(samples) >= repetitions)
    check(state['tag'] + suffix + '_no_derivation_hash_copy_or_full_format', before == dict(state['heavy_draw_calls']))
    guard_cost_per_control(state['tag'] + suffix, consent)
    limit = int(parts()['region'].height / (geometry()[2] + 8)) + 120
    check(state['tag'] + suffix + '_visible_rows_only', all(row['text_rows'] <= limit for row in samples))
    return samples


def scroll_to_last(call, marker, screenshot):
    layout = layout_for(call)
    index = next(index for index in range(len(layout.details) - 1, -1, -1) if marker in layout.details[index][0])
    view = chat_view._views[parts()['area'].session_uid]
    view['expanded'] = {('approval', call.id)}
    redraw()
    _, bottom, _, visible = view['message_viewport']
    line_height = geometry()[2] + 8
    wanted = bottom + view['content_height'] - 52 - len(layout.preview) * line_height - 14 - index * line_height
    desired = max(0, min(view['max_scroll'], wanted - (bottom + visible / 2)))
    chat_view._scroll[(parts()['area'].session_uid, controller.state['id'])] = min(view['max_scroll'], desired + 66)
    event('WHEELDOWNMOUSE', x=parts()['region'].width / 2 / chat_view.ui_scale(), y=bottom + visible / 2)
    redraw()
    check(state['tag'] + '_wheel_reaches_last_mandatory_control',
          any(marker in row['value'] and bottom <= row['y'] <= bottom + visible for row in state['last_draw_text']))
    capture(screenshot)


def resize_chat(desired):
    """The chat's edge dragged to ``desired`` (``qa_input.resize_area``: the pointer on the edge first); a generator,
    returning the width it had."""
    import qa_input
    context = parts()
    area = context['area']
    previous = area.width
    result = yield from qa_input.resize_area(context['window'], area, desired)
    check(state['tag'] + '_native_area_resize_executed', 'FINISHED' in result)
    return previous


def record_case(label, call, prepared_ms, elapsed, collapsed, expanded):
    layout = layout_for(call)
    slices = state['cold_slices'][label]
    report['cases'][label] = {'snapshot_ms': round(prepared_ms, 3), 'preparation_wall_ms': round(elapsed * 1000, 3),
        'timer_slices': slices, 'max_timer_slice_ms': round(max((row['ms'] for row in slices), default=0), 3),
        'summary_rows': len(layout.preview), 'detail_rows': len(layout.details),
        'required_checks': len(call._approval_review.arguments['expected_checks']),
        'prepared_json_bytes': len(call._approval_review.encoded.encode('utf-8')),
        'collapsed_draws': collapsed, 'expanded_draws': expanded,
        'font_and_shaping_calls': {key.split('/', 1)[1]: value for key, value in state['font'].items() if key.startswith(label + '/')}}
    (OUT / 'complete-review-ui-progress.json').write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
    print('COMPLETE_REVIEW_UI_CASE ' + json.dumps({'case': label, 'detail_rows': len(layout.details),
          'timer_slices': len(slices), 'max_slice_ms': report['cases'][label]['max_timer_slice_ms']}), flush=True)


def workload_trials():
    factories = (('ordinary', ordinary), ('material_1088', largest_material),
                 ('near_budget', lambda: text_program('x' * 1024, large=True)))
    for name, factory in factories:
        for trial in range(5):
            label = name + '_%d' % trial
            state['tag'] = state['phase'] = label
            call, prepared_ms = mount(factory(), label)
            check(label + '_complete_required_predicates_in_snapshot',
                  len(call._approval_review.arguments['expected_checks']) == {'ordinary': 3, 'material_1088': 1088, 'near_budget': 1}[name])
            started = time.monotonic()
            layout = yield from wait_layout(call)
            elapsed = time.monotonic() - started
            full_controls(call, layout, parity=name == 'ordinary', baseline=name == 'ordinary')
            collapsed, expanded = warm_draws(call, False), warm_draws(call, True)
            if name != 'ordinary':
                check(label + '_preparation_yielded_before_all_details', any(row['pending'] for row in state['cold_slices'][label]))
            if trial == 0 and name != 'ordinary':
                marker = 'LAST_REQUIRED_MATERIAL' if name == 'material_1088' else 'LAST_REQUIRED_VALUE'
                scroll_to_last(call, marker, name + '-last-required-control.png')
            record_case(label, call, prepared_ms, elapsed, collapsed, expanded)
            if name == 'material_1088' and trial == 0:
                yield from reflow_existing(call)
                state['tag'] = label
            controller.cancel_tools('Completed display-only timing trial', persist=False)
            check(label + '_cancel_drops_snapshot', getattr(call, '_approval_review', None) is None)
            yield .01


def quoted_arabic_header():
    label = state['tag'] = state['phase'] = 'quoted_arabic_header'
    title = 'ضبط المواد ' + ' ثم '.join(
        '«material_%02d.exr» ' % index + rtl_text.isolate_left_to_right('مجلد/textures/')
        for index in range(24))
    original = approval_review.approval_message

    def message(*args, **kwargs):
        return dict(original(*args, **kwargs), title=rtl_text.to_visual(title))

    with qa_look.look(language='ar_EG'), patch.object(approval_review, 'approval_message', message):
        check(label + '_actual_locale', ui_text.language() == 'ar')
        previous = yield from resize_chat(340)
        yield .05
        try:
            call, prepared_ms = mount(ordinary(), label)
            started = time.monotonic()
            layout = yield from wait_layout(call)
            elapsed = time.monotonic() - started
            redraw()
            key = label + '/chat_card_draw.title_rows'
            check(label + '_laid_out_once_at_effective_width', state['font'].get(key, {}).get('calls') == 1)
            collapsed, expanded = warm_draws(call, False), warm_draws(call, True)
            check(label + '_warm_draws_did_not_lay_out_title_again', state['font'][key]['calls'] == 1)
            check(label + '_wrapped_and_elided', len(layout.summary.title.header) == 2 and
                  '…' in layout.summary.title.header[-1])
            record_case(label, call, prepared_ms, elapsed, collapsed, expanded)
            capture(label + '.png')
        finally:
            controller.cancel_tools('Completed long Arabic approval timing fixture', persist=False)
            if sys.exc_info()[0] is not GeneratorExit:   # A closing generator may not wait.
                yield from resize_chat(previous)
    yield .05


def owned_arabic_details():
    logical = rtl_text.isolate("التعليمات هنا X 'one two")
    longer = rtl_text.isolate("التعليمات هنا X 'one two three four' هناك")
    original = approval_review.approval_message

    def message(*args, **kwargs):
        return dict(original(*args, **kwargs), title=rtl_text.to_visual(logical))

    with qa_look.look(language='ar_EG'), patch.object(approval_review, 'approval_message', message):
        for evicted in (False, True):
            label = state['tag'] = state['phase'] = 'arabic_details_' + ('eviction' if evicted else 'collision')
            call, _ = mount(ordinary(), label)
            owner, width, size = geometry()
            scale = chat_view.ui_scale()
            wrap = partial(canvas_wrap.iter_wrap, scale=scale)
            # Pause at the publication boundary with Details still waiting for its first row.
            call._approval_review.layouts.pop(owner, None)
            while layout_for(call) is None or not layout_for(call).preview:
                approval_review.advance_review_layout(call, owner, width, size, chat_view._font, chat_view._mono,
                                                      wrap, 0, scale=scale)
            check(label + '_details_wait_at_the_publication_boundary', not layout_for(call).details)
            view = chat_view._views[owner]
            view['expanded'].add(('approval', call.id))
            visual = layout_for(call).summary.title.value
            font = chat_view._font
            measure = lambda text: chat_view.measure(text, size - 1, font, scale=scale, shaped=False)
            with rtl_text.probing():
                expected = rtl_text.rows_to_visual(logical, measure, width)
            with patch.object(rtl_isolate, '_ISOLATED', {}), patch.object(rtl_isolate, '_ISOLATED_LIMIT', 32):
                alias = rtl_text.rows_to_visual(longer, len, 24)[0]
                check(label + '_colliding_row_has_split_quote', alias == visual and bool(rtl_isolate._ISOLATED[alias][1]))
                if evicted:
                    for index in range(33):
                        rtl_text.to_visual(rtl_text.isolate('مجلد ' + str(index)))
                    check(label + '_title_is_absent_from_history', visual not in rtl_isolate._ISOLATED)
                with patch.object(rtl_text, '_recall', wraps=rtl_text._recall) as recalled:
                    layout = yield from wait_layout(call)
                    check(label + '_details_do_not_recall_title_by_visual_value',
                          all(args.args != (visual,) for args in recalled.call_args_list))
            import qa_text_draws
            blocks, card_draw, code = [], chat_card_draw.draw, chat_card_draw._code
            recorder, live = qa_text_draws.Recorder(), {'mine': False}

            def matching(role, message, rows, key, top, bottom, ctx):
                """Marks the matching call's own card while it draws (the reviews of f4a849770ff and bcf643173f3,
                MUST 6: a title painted elsewhere on the canvas, or elsewhere on this card, proves nothing)."""
                live['mine'] = key == call.id
                try:
                    return card_draw(role, message, rows, key, top, bottom, ctx)
                finally:
                    live['mine'] = False

            def details(rows, y, width_, size_, line_height, band, font_):
                """That card's Details block: the glyphs it submits to blf (qa_text_draws), in order."""
                if not live['mine']:
                    return code(rows, y, width_, size_, line_height, band, font_)
                start, recorder.recording = len(recorder.draws), True
                try:
                    return code(rows, y, width_, size_, line_height, band, font_)
                finally:
                    recorder.recording = False
                    blocks.append(recorder.draws[start:])
            with recorder, patch.object(chat_card_draw, 'draw', matching), \
                    patch.object(chat_card_draw, '_code', details):
                redraw()
            title_rows = tuple(expected)
            # Glyphs on screen: a blank separator has none, and a row sent past the view is the scissor's to drop.
            block = [d for d in (blocks[-1] if blocks else []) if d.inked and (d.clip is None or d.touches(d.clip))]
            drawn = qa_text_draws.rows(block)
            state['owned_rows_drawn'] = [text for text, _group in drawn[:len(title_rows) + 1]]
            # The title's rows open the block, top to bottom as submitted, in the proportional font, each wholly inside
            # its scissor from side to side and touching it, and the rows between the block's first and last wholly
            # inside it (the reviews of bcf643173f3 and aa21d6542bd).

            def across(d):
                return d.clip is None or (d.clip[0] - 0.5 <= d.box[0] and d.box[2] <= d.clip[0] + d.clip[2] + 0.5)
            titled = [d for _text, group in drawn[:len(title_rows)] for d in group]
            in_order = all(a.baseline > b.baseline - 1.0 for a, b in zip(block, block[1:]))
            # The title's rows wholly inside on both axes (the fixture keeps the title in view; 3ebfb6d2fba).
            in_clip = all(across(d) and d.shown() for d in titled) and all(
                d.shown() for _text, group in drawn[1:-1] for d in group)
            check(label + '_owned_rows_reach_draw', view['last_detail_rows'][:len(title_rows)] == title_rows and
                  tuple(row for row, _ in layout.details[:len(title_rows)]) == title_rows and bool(title_rows)
                  and tuple(text for text, _group in drawn[:len(title_rows)]) == title_rows and in_order and in_clip
                  and all(d.font == font for d in titled))
            check(label + '_actual_proportional_font_and_width', view['last_detail_font'] == font and
                  all(measure(row) <= width for row in title_rows))
            check(label + '_review_action_visible', bool(hit('review', call)))
            capture(label + '.png')
            controller.cancel_tools('Completed owned Arabic Details fixture', persist=False)
    yield .05


TEXT_CASES = (
    ('english_word', 'en_US', 'x' * 1024),
    ('cjk', 'ja_JP', ('日本語の設定と検証値' * 128)[:1024]),
    ('arabic', 'ar_EG', ('إعدادات التحقق الكاملة ' * 80)[:1024]),
    ('mixed_combining', 'en_US', ('Value e\u0301 A\u0308 日本語 العربية 123 [x] ' * 80)[:1024]),
    ('numeric_presentation', 'ar_EG', ('1 ' * 500) + '\ufe8f'),
    ('combining_presentation', 'ar_EG', 'a' + '\u0301' * 1022 + '\ufe8f'),
)


def reflow_existing(call):
    """Resize and switch language on the same complete 1,088-check snapshot."""
    state['tag'] = state['phase'] = 'existing_1088_reflow'
    review, old_layout = call._approval_review, layout_for(call)
    width_before = parts()['area'].width
    yield from resize_chat(max(280, width_before - 120))
    yield .08
    layout = yield from wait_layout(call)
    check('actual_resize_rebuilds_same_request_layout', layout is not old_layout and layout.key[0] != old_layout.key[0])
    full_controls(call, layout)
    old_layout = layout
    bpy.context.preferences.view.language = 'ja_JP'
    yield .15
    layout = yield from wait_layout(call)
    check('actual_locale_change_rebuilds_same_request_layout', layout is not old_layout and ui_text.language() == 'ja')
    full_controls(call, layout)
    check('reflow_preserves_complete_snapshot_and_digest', call._approval_review is review
          and len(review.arguments['expected_checks']) == 1088)
    bpy.context.preferences.view.language = 'en_US'
    yield from resize_chat(width_before)
    yield .1
    yield from wait_layout(call)


def drawn_text():
    return [row['value'] for row in state['last_draw_text']]


def preparing_and_late_label_cards():
    """Opened Details say they are being prepared; late display labels never hide a drawn card."""
    state['tag'] = state['phase'] = 'preparing_details_note'
    call, _ = mount(largest_material(), state['tag'])
    owner, width, size = geometry()
    chat_view._views[owner]['expanded'].add(('approval', call.id))
    deadline = time.monotonic() + 60
    layout = None
    # Publish only the summary within this step, so no timer tick can complete the Details first.
    while layout is None or not layout.preview:
        assert time.monotonic() < deadline, 'The 1,088-check summary was not published'
        approval_review.advance_review_layout(call, owner, width, size, chat_view._font, chat_view._mono,
                                              chat_view.iter_wrap, time.monotonic() + .002)
        layout = layout_for(call)
    check('preparing_fixture_has_summary_without_details', layout.iterator is not None and not layout.details)
    redraw()
    check('opened_details_being_prepared_say_so', 'Preparing details…' in drawn_text() and 'Hide details' not in drawn_text())
    check('preparing_card_keeps_its_real_approve_hit', bool(hit('approve', call)))
    capture('approval-preparing-details.png')
    layout = yield from wait_layout(call)
    redraw()
    check('published_details_replace_the_preparing_note', 'Hide details' in drawn_text() and 'Preparing details…' not in drawn_text())
    state['tag'] = state['phase'] = 'late_labels_keep_card'
    old_preview, old_details, token = layout.preview, layout.details, call._approval_review.token
    call.target_labels = {call.arguments['write_set'][0]['handle']: 'Late label fixture'}
    redraw()
    rows = approval_review.review_rows(call, owner, width, size, chat_view._font, chat_view._mono, chat_view.wrap, True)
    check('late_labels_keep_the_drawn_card', rows[0] is old_preview and rows[1] is old_details)
    check('late_labels_keep_the_real_approve_hit', bool(hit('approve', call)))
    check('kept_card_still_carries_the_current_review_token',
          chat_view._views[owner].get('approval_review') == (call.id, token) and call._approval_review.token is token)
    layout = yield from wait_layout(call)
    shown = '\n'.join(row for row, _ in layout.preview + layout.details)
    check('late_labels_replace_the_card_when_ready', layout.preview is not old_preview and 'Late label fixture' in shown)
    controller.cancel_tools('Completed preparing and late-label fixture', persist=False)
    check('late_label_fixture_never_authorized', not call.authorized and not controller.native_jobs)
    yield .01


def locale_width_matrix():
    check('international_build_available', bool(bpy.app.build_options.international))
    bpy.context.preferences.view.use_translate_interface = True
    original_font_size = parts()['area'].spaces.active.font_size
    for text_name, locale, value in TEXT_CASES:
        bpy.context.preferences.view.language = locale
        yield .15
        check(text_name + '_actual_locale_changed', ui_text.language() == locale.split('_')[0])
        for width_name, desired in (('small', 340), ('large', min(840, int(window.width * .7)))):
            label = text_name + '_' + width_name
            state['tag'] = state['phase'] = label
            yield from resize_chat(desired)
            yield .05
            ordinary_call, _ = mount(ordinary(), 'ordinary_' + label)
            ordinary_layout = yield from wait_layout(ordinary_call)
            full_controls(ordinary_call, ordinary_layout, parity=True, baseline=True)
            warm_draws(ordinary_call, False)
            warm_draws(ordinary_call, True)
            # The submitted array has up to 32,768 characters. A presentation
            # bound may use ordered Item lines; every scalar must still appear.
            program = text_program([value] * 32)
            if text_name in {'numeric_presentation', 'combining_presentation'}:
                target = program['write_set'][0]['handle']
                program = validate_program({'mode': 'APPLY', 'write_set': program['write_set'],
                    'operations': [operation('property_set', target, values={'v': [value] * 32})], 'expected_checks': []})
            call, prepared_ms = mount(program, label)
            started = time.monotonic()
            layout = yield from wait_layout(call)
            elapsed = time.monotonic() - started
            text = full_controls(call, layout, parity=True)
            check(label + '_all_32_long_scalar_values_preserved', text.count(value) >= 32)
            collapsed, expanded = warm_draws(call, False), warm_draws(call, True)
            record_case(label, call, prepared_ms, elapsed, collapsed, expanded)
            report['cases'][label].update(locale=ui_text.language(), region_width=parts()['region'].width,
                                         submitted_scalar_characters=len(value) * 32,
                                         maximum_control_line_chars=max(map(len, text.split('\n'))))
            old_layout = layout
            parts()['area'].spaces.active.font_size = original_font_size + 4
            owner, width, size = geometry()
            check(label + '_font_change_hides_old_layout', approval_review.review_rows(
                call, owner, width, size, chat_view._font, chat_view._mono, chat_view.wrap, True) == ((), ()))
            layout = yield from wait_layout(call)
            check(label + '_font_change_rebuilds_layout', layout is not old_layout)
            full_controls(call, layout, parity=True)
            parts()['area'].spaces.active.font_size = original_font_size
            yield from wait_layout(call)
            if width_name == 'large':
                capture(text_name + '-large-details.png')
            controller.cancel_tools('Completed locale/width display fixture', persist=False)
            yield .01
            for trial in range(1, 5):
                repeated = label + '_trial_%d' % trial
                state['tag'] = state['phase'] = repeated
                repeat_call, prepared_ms = mount(program, repeated)
                started = time.monotonic()
                repeat_layout = yield from wait_layout(repeat_call)
                elapsed = time.monotonic() - started
                repeated_text = full_controls(repeat_call, repeat_layout)
                check(repeated + '_all_long_values_retained', repeated_text.count(value) >= 32)
                collapsed, expanded = warm_draws(repeat_call, False), warm_draws(repeat_call, True)
                record_case(repeated, repeat_call, prepared_ms, elapsed, collapsed, expanded)
                report['cases'][repeated].update(locale=ui_text.language(), region_width=parts()['region'].width,
                                                 submitted_scalar_characters=len(value) * 32)
                controller.cancel_tools('Completed repeated native font measurement', persist=False)
                yield .01
    bpy.context.preferences.view.language = 'en_US'
    yield .1


def stale_manual_approval_cases():
    state['tag'] = state['phase'] = 'native_approval_positive_control'
    call, _ = mount(ordinary(), state['tag'])
    yield from wait_layout(call)
    redraw()
    x, y = yield from press_approve(call)
    check('native_event_queue_reaches_actual_approval_handler',
          chat_view._views[parts()['area'].session_uid].get('pressed_approval_review') == (call.id, call._approval_review.token))
    native_event('LEFTMOUSE', 'RELEASE', x, y)
    yield .08
    check('native_approval_positive_control_authorizes_without_staging', call.authorized and not controller.native_jobs)
    controller.cancel_tools('Discard native event positive control before execution', persist=False)
    for change in ('arguments', 'program_arguments', 'binding', 'document', 'in_place', 'cancel'):
        label = 'stale_' + change
        state['tag'] = state['phase'] = label
        call, _ = mount(ordinary(), label)
        yield from wait_layout(call)
        redraw()
        x, y = yield from press_approve(call)
        old_review = call._approval_review
        check(label + '_native_press_captured_review_token',
              chat_view._views[parts()['area'].session_uid].get('pressed_approval_review') == (call.id, old_review.token))
        if change == 'arguments':
            call.arguments = copy.deepcopy(call.arguments)
        elif change == 'program_arguments':
            call.program_arguments = copy.deepcopy(call.arguments)
        elif change == 'binding':
            call.precondition = call.precondition._replace(generation=1)
        elif change == 'document':
            call.document = ('different-native-document',)
        elif change == 'in_place':
            call.arguments['operations'][0]['parameters']['name'] = 'Changed after mouse press'
        else:
            controller.cancel_tools('Cancelled between actual mouse press and release', persist=False)
        # No redraw: these are the old card's real hit coordinates and token.
        native_event('LEFTMOUSE', 'RELEASE', x, y)
        yield .08
        check(label + '_old_hit_cannot_authorize', not call.authorized and not call.approved and not controller.native_jobs)
        check(label + '_artist_scene_unchanged', scene_signature() == report['scene_baseline'])
        check(label + '_old_snapshot_unavailable', approval_review._current_review(call) is None)
        if change != 'cancel':
            controller.cancel_tools('Finish stale manual-hit fixture', persist=False)
        check(label + '_snapshot_released_after_request', getattr(call, '_approval_review', None) is None)
        check(label + '_old_snapshot_not_retained_by_view', all(value is not old_review for value in
                                                               chat_view._views[parts()['area'].session_uid].values()))
        yield .01
    state['tag'] = state['phase'] = 'explicit_reprepare'
    call, _ = mount(ordinary(), state['tag'])
    yield from wait_layout(call)
    old = call._approval_review
    call.arguments['operations'][0]['parameters']['name'] = 'Fresh explicit review'
    call.precondition = approval_review.prepare_review(call, binding(call.arguments))
    check('explicit_update_gets_new_review_token', call._approval_review.token != old.token)
    layout = yield from wait_layout(call)
    check('explicit_update_shows_new_controls', 'Fresh explicit review' in full_controls(call, layout, parity=True))
    controller.cancel_tools('Completed explicit update fixture', persist=False)


def partial_bound_program():
    arguments = text_program(.2)
    arguments['operations'][0]['parameters']['edits'] = [
        {'op': 'set', 'node': 'Math', 'inputs': {'Value': 1}},
        {'op': 'set', 'node': 'Other', 'inputs': {'Scale': 2}},
        {'op': 'set', 'node': 'Math', 'settings': {'operation': 'MULTIPLY'}}]
    return validate_program(arguments)


def bound_obligation_cases():
    """Partial read-back and stale bound controls remain visible and fail closed."""
    state['tag'] = state['phase'] = 'bound_partial_verification'
    call, _ = mount(partial_bound_program(), state['tag'])
    layout = yield from wait_layout(call)
    bundle = call.precondition.obligations
    text = full_controls(call, layout)
    displayed = approval_review.review_arguments(call)
    check('partial_bundle_retains_known_checks_and_unproved_obligations',
          bool(bundle.checks()) and bool(bundle.unknowns()) and bool(displayed.get('unverified_effects')))
    check('partial_verification_warning_and_exact_reason_visible',
          'Verification is partial.' in text and 'Unverified effects' in text and 'opaque node settings' in text)
    check('partial_affected_value_and_surviving_other_node_visible',
          displayed['unverified_effects'][0]['affected'][0]['nodes'] == [{'name': 'Math', 'inputs': {'Value': 1}}]
          and any(node.get('name') == 'Other' and node.get('inputs') == {'Scale': 2}
                  for row in displayed['expected_checks'] for node in row.get('nodes', [])))
    warm_draws(call, False)
    warm_draws(call, True)
    scroll_to_last(call, 'opaque node settings', 'bound-partial-verification-reason.png')
    controller.cancel_tools('Completed bound partial review fixture', persist=False)

    state['tag'] = state['phase'] = 'stale_bound_controls'
    call, _ = mount(text_program(.2), state['tag'])
    yield from wait_layout(call)
    original_bundle = call.precondition.obligations
    original_encoded = original_bundle.encoded
    redraw()
    x, y = yield from press_approve(call)
    check('bound_native_press_captures_frozen_review_token',
          chat_view._views[parts()['area'].session_uid].get('pressed_approval_review') == (call.id, call._approval_review.token))
    call.arguments['operations'][0]['parameters']['edits'][0]['settings']['setting_00'] = .8
    native_event('LEFTMOUSE', 'RELEASE', x, y)
    yield .08
    check('changed_bound_controls_cannot_use_old_manual_approval', not call.authorized and not call.approved and not controller.native_jobs)
    check('stale_bound_snapshot_unavailable', approval_review._current_review(call) is None)
    check('bound_bundle_is_immutable_after_request_edit', original_bundle.encoded == original_encoded)
    refused = False
    try:
        approval_review.prepare_review(call, call.precondition)
    except ValueError:
        refused = True
    check('stale_private_bundle_cannot_prepare_new_controls', refused and call._approval_review is None)
    check('bound_stale_review_never_changes_artist_scene', scene_signature() == report['scene_baseline'])
    controller.cancel_tools('Completed stale bound review fixture', persist=False)
    yield .01


def independent_approval_path():
    state['tag'] = state['phase'] = 'approval_without_canvas'
    call, _ = mount(ordinary(), state['tag'])
    approval_review.clear_review(call)
    call.automatic = True
    approved = as_person(controller.approve_tool, call, BlenderExecutor(window), ui.document_key())
    check('configured_approval_does_not_depend_on_visible_layout', approved and call.authorized)
    check('display_fixture_never_starts_native_staging', not controller.native_jobs and not native_programs.runtime_is_staging())
    controller.cancel_tools('Discard authorized queue before any execution', persist=False)
    yield .01


def after_file_load():
    global window, controller, handler
    state['tag'] = state['phase'] = 'real_file_load'
    path = OUT / 'factory-review.blend'
    baseline = hashlib.sha256(path.read_bytes()).hexdigest()
    old_call, _ = mount(ordinary(), 'pending_when_document_loads')
    yield from wait_layout(old_call)
    bpy.ops.wm.open_mainfile(filepath=str(path))
    yield .4
    window = bpy.context.window_manager.windows[0]
    while not qa_boot.started():   # A loaded file may get Manual's tabs built: never dock while the layout moves.
        yield .1
    if not any(console.is_chat(area) for area in window.screen.areas):
        bpy.ops.angelo.open_chat(side='RIGHT')
        yield .4
    check('actual_file_load_discards_pending_review_snapshot', getattr(old_call, '_approval_review', None) is None)
    with bpy.context.temp_override(**parts()):
        check('fresh_chat_after_load_created', 'FINISHED' in bpy.ops.angelo.new_chat())
    controller = ui.get_controller()
    controller.refresh_models = lambda *args, **kwargs: None
    if bpy.app.timers.is_registered(ui.pump):
        bpy.app.timers.unregister(ui.pump)
    handler = qa_operator.stand_in(chat_view.ANGELO_OT_chat_input, window_pointer=window.session_uid,
                                   focused_area=parts()['area'].session_uid, session=controller.state['id'],
                                   selected_all=False, anchor=None, dragging=False, pending_click=None)
    check('file_load_retains_real_canvas_preparation_timer', bpy.app.timers.is_registered(chat_view.animate_popovers))
    call, _ = mount(ordinary(), 'after_real_file_load')
    layout = yield from wait_layout(call)
    full_controls(call, layout, parity=True)
    redraw()
    check('new_approval_after_load_has_real_manual_hit', bool(hit('approve', call)))
    check('file_load_rebinds_readable_native_font', blf.dimensions(chat_view._font, 'Approval review')[0] > 0)
    check('fixture_file_unchanged_after_load', hashlib.sha256(path.read_bytes()).hexdigest() == baseline)
    capture('approval-after-real-file-load.png')
    controller.cancel_tools('Completed actual file-load review fixture', persist=False)


def suite():
    yield from workload_trials()
    yield from quoted_arabic_header()
    yield from owned_arabic_details()
    yield from preparing_and_late_label_cards()
    yield from locale_width_matrix()
    yield from stale_manual_approval_cases()
    yield from bound_obligation_cases()
    yield from independent_approval_path()
    yield from after_file_load()


def finish(error=None):
    if state['done']:
        return None
    state['done'], state['tag'] = True, None
    if controller is not None:
        controller.cancel_tools('Complete review GUI fixture ended', persist=False)
    report.update(phase=state['phase'], heavy_draw_calls=dict(state['heavy_draw_calls']),
                  guard_consent=dict(state['consent']),
                  provider_started=any(item.provider is not None for item in ui._controllers.values()))
    report['checks']['no_provider_started'] = not report['provider_started']
    report['checks']['no_staged_native_scene'] = not native_programs.runtime_is_staging() and not any(
        scene.get('_angelo_program_stage') for scene in bpy.data.scenes)
    if window is not None and 'scene_baseline' in report:
        report['checks']['factory_scene_content_unchanged'] = scene_signature() == report['scene_baseline']
    if error:
        report['error'] = error
    modules = [approval_review, approvals, agent_workspace_ui, chat_card_draw, chat_view, canvas_wrap, canvas_rtl,
               rtl_text, ui, program_checks]
    if controller is not None:
        modules.append(sys.modules[type(controller).__module__])
    report['source_sha256'] = {str(Path(module.__file__).resolve()): hashlib.sha256(Path(module.__file__).read_bytes()).hexdigest()
                               for module in modules}
    report['fixture_sha256'] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    report['success'] = not error and all(report['checks'].values())
    (OUT / 'complete-review-ui.json').write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
    print('ANGELO_COMPLETE_REVIEW_UI ' + json.dumps({'success': report['success'], 'phase': report['phase'],
          'checks': report['checks'], 'error': error}), flush=True)
    bpy.types.SpaceConsole.draw_handler_remove(capture_handler, 'WINDOW')
    for module, name, original in reversed(originals):
        setattr(module, name, original)
    bpy.ops.wm.quit_blender()
    return None


def heartbeat():
    global window, controller, handler, steps
    if state['done']:
        return None
    try:
        assert time.monotonic() - state['started'] < 900, 'Disposable complete-review GUI fixture timed out'
        if state['phase'] == 'boot':
            if not qa_boot.started():   # Never dock or switch while Angelo's start-up still moves the layout.
                return .1
            window = bpy.context.window_manager.windows[0]
            report['scene_baseline'] = scene_signature()
            bpy.ops.angelo.open_chat(side='RIGHT')
            state['phase'] = 'layout'
            return .4
        if not qa_boot.started():
            return .05
        if state['phase'] == 'layout':
            controller = ui.get_controller()
            controller.refresh_models = lambda *args, **kwargs: None
            # No native/provider pump is needed: all large requests are solely
            # review inputs. The real canvas preparation timer stays enabled.
            if bpy.app.timers.is_registered(ui.pump):
                bpy.app.timers.unregister(ui.pump)
            with bpy.context.temp_override(**parts()):
                console.render(bpy.context, force=True)
                bpy.context.area.spaces.active.history[-1].body = 'Review fixture: no execution'
            handler = qa_operator.stand_in(chat_view.ANGELO_OT_chat_input, window_pointer=window.session_uid,
                                           focused_area=parts()['area'].session_uid, session=controller.state['id'],
                                           selected_all=False, anchor=None, dragging=False, pending_click=None)
            bpy.context.preferences.view.use_translate_interface = True
            bpy.context.preferences.view.language = 'en_US'
            bpy.ops.wm.save_as_mainfile(filepath=str(OUT / 'factory-review.blend'), check_existing=False)
            with bpy.context.temp_override(**parts()):
                check('fresh_chat_bound_to_saved_fixture', 'FINISHED' in bpy.ops.angelo.new_chat())
            controller = ui.get_controller()
            controller.refresh_models = lambda *args, **kwargs: None
            handler.session = controller.state['id']
            steps = suite()
        try:
            interval = next(steps)
        except StopIteration:
            state['phase'] = 'complete'
            return finish()
        return interval
    except Exception:
        return finish(traceback.format_exc())


bpy.app.timers.register(heartbeat, first_interval=.3, persistent=True)
