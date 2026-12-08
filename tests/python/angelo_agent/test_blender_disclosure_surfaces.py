# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""GUI: a paid or committing action on the Markup card, Enable Fast, the Flow run card, AI Render and Photo Drop is
offered only with its whole disclosure drawn where the person sees it, in several languages, at narrow and short views
and at 2x; and the Generate video confirmation names the provider a job goes to.

Real app, shipped fonts and catalogues, the real layouts and (Markup, AI Render, Photo Drop) the real draws in a 3D-view
draw handler. Each case records whether the action was offered (a hit was registered) and fails when it was offered
while a line of its disclosure was elided, cut, overlapped or outside the visible part of its surface, or when it was
withheld where there is room. The 2.2.0 audit of F5final16 found each of these on that tree; this suite fails there
(the negative control) and passes with the disclosure_gate surfaces. Stand-in accounts (no provider, no network).

Run it through run_native_suites.py (its manifest entry), or: angelo --factory-startup --enable-event-simulate
--disable-autoexec --python <this file> with ANGELO_EVAL_ADDON set; the verdict is
ANGELO_QA_DIR/disclosure-surfaces.json and the last line printed.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import traceback
import unicodedata
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import addon_utils
import bpy

assert '--factory-startup' in sys.argv and not bpy.app.background
OUT = Path(os.environ.get('ANGELO_QA_DIR') or Path(tempfile.gettempdir(), 'angelo-disclosure-surfaces'))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_DISABLE_DEFAULT_CHAT='1', ANGELO_DISABLE_INTRO='1', ANGELO_STATE_DIR=str(OUT / 'state'),
                  ANGELO_CONNECTIONS_DIR=str(OUT / 'accounts'), ANGELO_LIBRARY_DIR=str(OUT / 'library'))
import qa_boot  # noqa: E402
import qa_look  # noqa: E402
from angelo_agent import (ai_render, ai_render_card, card_draw, card_kit as kit, card_view, chat_popovers,  # noqa: E402
                          chat_view, flow_chat, markup_chrome, markup_edit, markup_layout as ml, photo_drop_card,
                          photo_drop_choices as choices, setup_card, studio_video_ui, ui_kit, ui_tokens as tk)
from angelo_agent.ui_text import iface_  # noqa: E402

bpy.context.preferences.view.show_splash = False
bpy.context.preferences.use_preferences_save = False
REPORT = OUT / 'disclosure-surfaces.json'
LANGUAGES = ('en_US', 'de', 'ru', 'ar', 'ja', 'th')   # Long Latin, Cyrillic, right-to-left, CJK, unspaced Thai.
SHOTS = ('de', 'ar')
IMAGE = {'kind': 'IMAGE', 'ready': True, 'id': 'gemini-3-pro-image', 'name': 'Nano Banana Pro', 'connection': 'c-qa',
         'account': 'QA Studio Google account for client work', 'mode': 'gemini_images_api', 'team': False}
MESH = {'id': 'meshy-7', 'mode': 'meshy_api', 'name': 'Meshy 7', 'account': 'QA Studio Meshy account for client work',
        'connection': 'c-mesh', 'ready': True, 'team': False, 'verified': True}
FAST = {True: "Claude Fast uses paid usage credits, not your subscription's included usage. Reasoning effort stays the same.",
        False: "Fast uses your connection's priority tier. Costs or quota usage can be higher. Reasoning effort stays the same."}
NEW = hasattr(ml, 'card_text')   # The fixed tree; the negative control (6434e7c) lays the same surfaces out the old way.


def letters(text):
    """The characters a reader sees, wherever rows broke: no spaces, no format controls (bidi marks, U+200B)."""
    # NFKC: a row wrapped from pre-shaped Arabic is shaped again, so its presentation forms differ from the whole
    # line's; the letters a reader sees are the same.
    # Letters and digits only: a right-to-left row also mirrors its brackets and moves its marks.
    return Counter(c for c in unicodedata.normalize('NFKC', text) if unicodedata.category(c)[0] in 'LN')


def found(texts, wanted):
    """Whether a contiguous run of drawn ``texts`` holds exactly ``wanted``'s characters (logical or shaped)."""
    targets = [letters(wanted), letters(chat_view.canvas_rtl.visual(wanted, remember=False))]
    for start in range(len(texts)):
        total = Counter()
        for end in range(start, min(len(texts), start + 12)):
            total += letters(texts[end])
            if total in targets:
                return True
            if all(any(total[c] > t[c] for c in total) for t in targets):
                break
    return False


def visible_texts(plan):
    """Text ops of a placed card a person sees: outside every clip, or wholly inside the open one."""
    texts, clip = [], None
    for op in plan.ops:
        if op[0] == 'clip':
            clip = op[1]
        elif op[0] == 'unclip':
            clip = None
        elif op[0] == 'text':
            _, line, _x, baseline, size, _color = op
            if clip is None or clip[1] - 0.5 <= baseline - 0.25 * size and baseline + 0.75 * size <= clip[1] + clip[3] + 0.5:
                texts.append(line)
    return texts


def inside_region(rect, region):
    return rect[0] >= -0.5 and rect[1] >= -0.5 and rect[0] + rect[2] <= region[0] + 0.5 and rect[1] + rect[3] <= region[1] + 0.5


# -- Markup: drawn by markup_chrome._card in the draw handler ------------------------------------------------------
def markup(case):
    width, height, s = case['region'] + (case['scale'],)
    model = dict(IMAGE)
    card = (markup_edit.TITLES['remove_bg'], markup_edit.card_lines('remove_bg', model, (2048, 2048)),
            markup_edit.RUN['remove_bg'])
    title, lines = markup_chrome._label(card[0]), [markup_chrome._label(line) for line in card[1]]
    plan = ml.layout(width, height, s, 'view', False, chat_view.measure,
                     card=(title, tuple(lines)) if NEW else len(lines))
    drawn = []
    real = chat_view.text

    def text(value, x, y, size=14, color=None, *args, **kwargs):
        drawn.append((value, x, size))
        return real(value, x, y, size, color, *args, **kwargs)
    with patch.object(chat_view, 'text', text):
        markup_chrome._card(plan, card, s, {'hover': None})
    offered = ('answer', True) in {(action, value) for _rect, action, value in plan['hits']}
    room = plan['card'][2] - 2 * ml.EDGE * s
    problems = []
    if offered:
        rows = [value for value, _x, _size in drawn]
        for line in [title] + lines:
            if not found(rows, line):
                problems.append('offered without its whole line: %r' % line)
        for value, _x, size in drawn:
            if chat_view.measure(value, size) > room + 0.5:
                problems.append('row wider than the card: %r' % value)
        if not inside_region(plan['card'], (width, height)):
            problems.append('card outside the view')
    elif case.get('roomy'):
        problems.append('withheld where it has room')
    return offered, problems


# -- Enable Fast: the popover's layout against its measured warning ------------------------------------------------
def fast(case):
    width, height = case['region']
    claude = case['claude']
    rows = chat_view.wrap(iface_(FAST[claude]), chat_popovers.popup_width(width) - 28 if NEW else min(256, width - 16) - 28,
                          12, chat_view._font)
    extra = {'needed': chat_popovers.fast_confirm_height(len(rows), False)} if NEW else {}
    geometry = chat_popovers.popup_layout('fast_confirm', width, height, (width - 210, 28, 130, 28), claude=claude,
                                          **extra)
    offered = geometry.get('whole', True)   # The control drew Enable Fast in every pass.
    h = geometry['rect'][3]
    lowest = 50 + 18 * (len(rows) - 1) + 4   # chat_view: the last warning row's bottom from the popover's top.
    problems = []
    if offered and h - lowest < 50:   # The buttons and their gap take the bottom 50.
        problems.append('Enable Fast offered over its own warning (%d rows in %d px)' % (len(rows), h))
    elif not offered and case.get('roomy'):
        problems.append('withheld where it has room')
    return offered, problems


# -- Flow run card in the chat ---------------------------------------------------------------------------------------
def flow(case):
    import test_native_flows as flows
    fl, assets = flows.hero_flow(), flows.library()
    review = flows.FakeReview(fl, flows.plan(fl, flows.evaluate(fl, flows.LibraryIndex(assets), catalog=flows.catalog)))
    call = SimpleNamespace(id='call', name='angelo_flow_run', precondition=review, approval=True, usage_label='QA',
                           arguments={'flow': 'Hero', 'expected_revision': None, 'scope': 'ALL'})
    extra = {'band': case['band']} if NEW else {}
    ops, _height = flow_chat.approval_layout(call, 16, 800, case['width'], chat_view._flow_wrap, 20, **extra)
    offered = 'approve' in {op[2] for op in ops if op[0] == 'hit'}
    problems = []
    if offered:
        for op in ops:   # Each step's account and cost, and the totals: flow_chat.draw elides a text wider than its room.
            if op[0] == 'text' and op[4] in (12, 13) and op[1] != '✓' and chat_view.measure(op[1], op[4]) > op[6] + 0.5:
                problems.append('offered beside an elided row: %r' % op[1])
        if case['band'][0] > 0 or case['band'][1] < 800:
            problems.append('offered while the card is partly outside the transcript')
    elif case.get('roomy'):
        problems.append('withheld where it has room')
    return offered, problems


# -- Cards: AI Render and Photo Drop, laid out and drawn by the card host's own view ---------------------------------
def ai_render_plan(case):
    card = ai_render_card.AiRenderCard(bpy.context.scene, [dict(IMAGE)], {})
    ui = kit.UiState()
    ui.scroll['card'] = case.get('scroll', 0.0)
    return card, card.layout(card_view.View(), case['region'][0], case['region'][1], case['scale'], ui)


def render(case):
    card, plan = ai_render_plan(case)
    billed = iface_(ai_render_card.BILLED, account=IMAGE['account'], price=card._price_text())
    offered = 'render' in {action for _rect, action, _value in plan.hits}
    problems = []
    if offered:
        if not found(visible_texts(plan), billed):
            problems.append('Render offered without its whole billing line in view')
        if not inside_region(plan.card, case['region']):
            problems.append('card outside the view')
    elif case.get('roomy'):
        problems.append('withheld where it has room')
    current['draw'] = plan
    return offered, problems


def photo(case):
    facts = choices.Facts(name='chair.jpg', model_photo=True, models=[dict(MESH)], model=dict(MESH), target='Table',
                          decal_target='Table')
    card = photo_drop_card.PhotoDropCard(facts, None, lambda action, card: None, area=1)
    ui = kit.UiState()
    ui.scroll['card'] = case.get('scroll', 0.0)
    view, s = card_view.View(), case['scale']
    plan = card.layout(view, case['region'][0], case['region'][1], s, ui)
    offered = choices.MAKE_3D in {action for _rect, action, _value in plan.hits}
    make = choices.rows(facts)[0]
    subtitle = iface_(make.subtitle, **dict(make.fields))
    price = photo_drop_card._trailing(make)[1]
    problems = []
    if offered:
        row = next((op for op in plan.ops if op[0] == 'kit' and op[1] == 'list_row'
                    and op[3].get('action') == choices.MAKE_3D), None)
        texts = visible_texts(plan)
        if row is None:
            problems.append('no Make a 3D model row drawn')
        else:
            params, rect = row[3], row[2]
            meta = params.get('trailing')
            room = rect[2] - 24 * s - (ui_kit.measure(view, meta[1], tk.TYPE_SMALL * s) + 12 * s if meta and meta[0] == 'meta' else 0)
            if ui_kit.measure(view, params['title'], tk.TYPE_BODY * s) > room + 0.5:
                problems.append('title elided: %r' % params['title'])
            shown = params.get('subtitle') or ''
            if shown and ui_kit.measure(view, shown, tk.TYPE_SMALL * s) > room + 0.5:
                problems.append('line elided beside its price: %r' % shown)
            if not shown and not found(texts, ' · '.join(filter(None, (subtitle, None if meta else price)))):
                problems.append('line not drawn whole under the row')
            if meta and meta[1] != price:   # Beside the row (never elided there), or wrapped into the line above.
                problems.append('price not drawn')
            clips = [op[1] for op in plan.ops if op[0] == 'clip']
            if clips and not any(c[1] - 0.5 <= rect[1] and rect[1] + rect[3] <= c[1] + c[3] + 0.5 for c in clips):
                problems.append('row scrolled out of view while clickable')
    elif case.get('roomy'):
        problems.append('withheld where it has room')
    current['draw'] = plan
    return offered, problems


def video(case):
    """The Generate video confirmation's provider sentences (the fixed tree's ``studio_video_ui.disclosure``)."""
    if not hasattr(studio_video_ui, 'disclosure'):
        return True, ['the video confirmation says fal for every provider (studio_ops._draw_video)']
    text = ' '.join(t for t, _icon in studio_video_ui.disclosure({'mode': case['mode'], 'team': False}, 2))
    other = 'fal' if case['mode'].startswith('seedream') else 'BytePlus'
    named = 'BytePlus' if case['mode'].startswith('seedream') else 'fal'
    import re
    problems = ([] if re.search(r'\b%s\b' % named, text) and not re.search(r'\b%s\b' % other, text)
                else ['names %s for a %s job: %r' % (other, named, text)])   # Whole words: German "falls" isn't fal.
    return True, problems


CASES = [
    ('markup', markup, {'region': (1400, 900), 'scale': 1.0, 'roomy': True}),
    ('markup', markup, {'region': (560, 900), 'scale': 2.0}),
    ('markup', markup, {'region': (1400, 260), 'scale': 1.0}),
    ('fast', fast, {'region': (420, 900), 'claude': True, 'roomy': True}),
    ('fast', fast, {'region': (420, 300), 'claude': True}),
    ('fast', fast, {'region': (420, 120), 'claude': False}),
    ('flow', flow, {'width': 900, 'band': (0, 2000), 'roomy': True}),
    ('flow', flow, {'width': 300, 'band': (0, 2000)}),
    ('flow', flow, {'width': 600, 'band': (0, 700)}),
    ('render', render, {'region': (1400, 900), 'scale': 1.0, 'roomy': True}),
    ('render', render, {'region': (700, 420), 'scale': 2.0}),
    ('render', render, {'region': (700, 420), 'scale': 2.0, 'scroll': 1e5}),
    ('photo', photo, {'region': (1400, 900), 'scale': 1.0, 'roomy': True}),
    ('photo', photo, {'region': (380, 1200), 'scale': 1.5}),
    ('photo', photo, {'region': (1200, 300), 'scale': 1.0, 'scroll': 1e5}),
    ('video', video, {'mode': 'seedream_api'}),
    ('video', video, {'mode': 'fal_api'}),
]
current = {}


def draw():
    """Runs the current case inside the 3D view's real draw handler; a card plan it leaves is drawn for the shot."""
    job = current.get('job')
    if job is None:
        return
    name, check, case = job
    current.pop('draw', None)
    try:
        current['result'] = check(case)
    except Exception:   # noqa: BLE001  Reported as the case's problem, never a hung suite.
        current['result'] = (None, ['error: ' + traceback.format_exc(limit=4)])
    if current.get('shot') and current.get('draw') is not None:
        card_draw.draw(card_view.View(), current['draw'])


def run_all():
    results = []
    window = bpy.context.window_manager.windows[0]
    area = max((a for a in window.screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)
    handle = bpy.types.SpaceView3D.draw_handler_add(draw, (), 'WINDOW', 'POST_PIXEL')
    identifiers = list(bpy.app.translations.locales)
    token = qa_look.current()
    try:
        for code in LANGUAGES:
            language = setup_card.resolve(code, identifiers)
            if language is None:
                results.append({'language': code, 'problems': ['not built in']})
                continue
            qa_look.apply(language=language)
            for index, (name, check, case) in enumerate(CASES):
                shot = code in SHOTS and name in ('markup', 'render', 'photo') and not case.get('roomy')
                current.update(job=(name, check, case), shot=shot)
                current.pop('result', None)
                area.tag_redraw()
                with bpy.context.temp_override(window=window, area=area):
                    bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=1)
                offered, problems = current.pop('result', (None, ['not drawn']))
                row = {'language': code, 'case': name, 'config': {k: v for k, v in case.items()}, 'offered': offered,
                       'problems': problems}
                if shot:
                    row['screenshot'] = 'disclosure-%s-%s-%d.png' % (code, name, index)
                    with bpy.context.temp_override(window=window):
                        bpy.ops.screen.screenshot(filepath=str(OUT / row['screenshot']))
                results.append(row)
        current.clear()
    finally:
        bpy.types.SpaceView3D.draw_handler_remove(handle, 'WINDOW')
        qa_look.restore(token)
    success = all(not r['problems'] for r in results) and len(results) == len(LANGUAGES) * len(CASES)
    return success, results


def main():
    try:
        success, results = run_all()
        failed = [(r['language'], r.get('case'), r['problems']) for r in results if r['problems']]
        REPORT.write_text(json.dumps({'success': success, 'phase': 'complete', 'tree': 'fixed' if NEW else 'control',
                                      'failed': failed,
                                      'results': results}, ensure_ascii=False, indent=1), encoding='utf-8')
        print('DISCLOSURE_SURFACES %s %s %d passes, %d failed: %s' % ('PASS' if success else 'FAIL',
              'fixed' if NEW else 'control', len(results), len(failed), failed), flush=True)
    except Exception:
        REPORT.write_text(json.dumps({'success': False, 'error': traceback.format_exc()}), encoding='utf-8')
        print('DISCLOSURE_SURFACES ERROR', traceback.format_exc(), flush=True)
    bpy.ops.wm.quit_blender()


addon_utils.enable('angelo_agent', default_set=False, persistent=False)   # Its real draw resources (chat_view.register).
bpy.app.timers.register(qa_boot.gated(main), first_interval=1.0)
