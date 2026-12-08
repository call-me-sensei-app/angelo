# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""GUI: at the library's narrowest width (380 px) the Fab notes that say what an action commits the person to are drawn
whole, in every shipped language, whenever that action is offered.

Add to scene on an asset not yet in the person's Fab library also adds it there, accepting its license; Buy on Fab
takes them to buy it. Each note is drawn by the library overlay's own draw handler (``library_overlay._draw``: its
layout, the Fab panel and notice, right-to-left mirroring), with the real Painter, the shipped font and the shipped
catalogues, for each of setup_card.LANGUAGES, also with the add's "Added" outcome still showing and with the versions
scrolled. A pass that offers the action must have drawn the whole note: a contiguous run of rows holding exactly its
characters (in reading order for every left-to-right language), each row unelided, inside the panel and clear of the
button, with no status drawn over it. The 2.2.0 audit of F5final16 found the German, Dutch and
Russian acceptance notes dropped at 380 px with Add to scene still enabled; on that tree this suite fails for them.

Stand-in Fab state (no browser, account or network): the listing, its license and its versions are fixtures; the
layout pins the library at BROWSE_MIN. Run: angelo --factory-startup --enable-event-simulate --disable-autoexec
--python <this file>; the verdict is ANGELO_QA_DIR/fab-notice-width.json and the last line printed.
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
from unittest.mock import patch

import addon_utils
import bpy

assert '--factory-startup' in sys.argv and not bpy.app.background
OUT = Path(os.environ.get('ANGELO_QA_DIR') or Path(tempfile.gettempdir(), 'angelo-fab-notice-width'))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_DISABLE_DEFAULT_CHAT='1', ANGELO_DISABLE_INTRO='1', ANGELO_STATE_DIR=str(OUT / 'state'),
                  ANGELO_CONNECTIONS_DIR=str(OUT / 'accounts'), ANGELO_LIBRARY_DIR=str(OUT / 'library'))
import qa_boot  # noqa: E402
import qa_look  # noqa: E402
from angelo_agent import (canvas_rtl, chat_view, fab_overlay, fab_overlay_footer, fab_ui, library_overlay_draw as look,  # noqa: E402
                          setup_card)
from angelo_agent.ui_text import iface_  # noqa: E402

bpy.context.preferences.view.show_splash = False
bpy.context.preferences.use_preferences_save = False
REPORT = OUT / 'fab-notice-width.json'
SHOTS = ('de', 'nl', 'ru', 'ar', 'ja')   # Captured for review: the audit's three, a right-to-left and a CJK language.

# The notes, spelled as their msgids (the catalogue's keys), with what each case shows.
ACCEPT = 'Also adds it to your Fab library, accepting {license}.'
LICENSES = {'Fab Standard': 'the Fab Standard License', 'CC-BY-4.0': 'the CC BY 4.0 license'}
BUY = 'This asset is paid. Buy it on Fab, then add it here.'
CASES = (('accept-fab-standard', 'Fab Standard'), ('accept-cc-by', 'CC-BY-4.0'), ('buy', None),
         ('accept-fab-standard-after-added', 'Fab Standard'), ('accept-fab-standard-scrolled', 'Fab Standard'))
ITEM = 'fab:00000000-0000-4000-8000-0000000000aa'


def view_for(case, license, count=4):
    common = {'status': 'connected', 'lookup_status': 'ready', 'generation': 'a' * 32, 'request_id': 7}
    if case == 'buy':
        return dict(common, reason_code='PURCHASE_REQUIRED', selected_item=None, selected_item_id=None, variants=[],
                    items=[{'id': ITEM, 'title': 'QA Paid Crate', 'price': '$12.99', 'paid': True, 'thumb': None}])
    variants = [{'id': 'v%d' % i, 'label': 'crate_%d' % i, 'format': 'glb', 'supported': True,
                 'size_bytes': 4_200_000 + i, 'maximum_bytes': 4_200_000 + i} for i in range(count)]
    item = {'id': ITEM, 'title': 'QA Crate', 'author': 'QA Studio', 'license': license,
            'access': 'acquisition_required', 'import_ready': False}
    return dict(common, reason_code='ACQUISITION_REQUIRED', selected_item=item, selected_item_id=ITEM,
                selected_variant_id=None, variants=variants, items=[])


def expected_note(case, license):
    if case == 'buy':
        return iface_(BUY)
    return iface_(ACCEPT, license=iface_(LICENSES[license]))


def letters(text):
    """The characters a reader sees, wherever the rows broke: no spaces, no format controls (bidi marks, U+200B)."""
    return Counter(c for c in text if not c.isspace() and unicodedata.category(c) != 'Cf')


def note_run(texts, note, ordered):
    """The contiguous drawn rows holding exactly the note's characters (in reading order where ``ordered``: every
    left-to-right language, Thai's U+200B breaks included), else None. Right-to-left rows are visual: their characters
    must match as a set of counts."""
    wanted = [letters(note), letters(canvas_rtl.visual(note, remember=False))]
    plain = ''.join(c for c in note if not c.isspace() and unicodedata.category(c) != 'Cf')
    for start in range(len(texts)):
        total = Counter()
        for end in range(start, min(len(texts), start + 8)):
            total += letters(texts[end][0])
            if total in wanted:
                run = texts[start:end + 1]
                joined = ''.join(c for text in run for c in text[0] if not c.isspace()
                                 and unicodedata.category(c) != 'Cf')
                return run if not ordered or joined == plain else None
            if any(total[c] > max(w[c] for w in wanted) for c in total):
                break
    return None


current = {'texts': []}
_text = look.Painter.text


def recording_text(self, value, x, y, size, color=None, width=None):
    """The production Painter's text, recorded in layout coordinates (before its own right-to-left mirroring)."""
    current['texts'].append((value, x, y, size, width, self))
    return _text(self, value, x, y, size, *(() if color is None else (color,)), width=width)


def check(name, language, license, state, adds_label=None):
    texts, rects, scale = current['texts'], state['rects'], chat_view.ui_scale()
    note = expected_note(name, license)
    adds = [rect for rect, action, _value in state['hits'] if action == 'fab_add_scene']
    panel = rects['panel']
    row = {'language': language, 'case': name, 'note': note, 'offered': bool(adds),
           'panel_width': round(panel[2] / scale, 1), 'mirrored': state.get('mirror') is not None}
    problems = []
    if abs(panel[2] - look.BROWSE_MIN * scale) > 0.5:
        problems.append('the library is not at its narrowest width')
    run = note_run(texts, note, ordered=language not in ('ar',))
    row['rows'] = [text[0] for text in run] if run else None
    if adds:
        if run is None:
            problems.append('offered without its whole note drawn, in order')
        else:
            button = adds[0]
            for value, x, y, size, width, paint in run:
                used = paint.measure(value, size)
                if width is not None and used > width + 0.5:
                    problems.append('row elided: %r' % value)
                if x < panel[0] or x + used > button[0] + 0.5 or y < panel[1] or y > panel[1] + panel[3]:
                    problems.append('row outside its room: %r' % value)
            notice = state.get('notice')
            if notice and any(notice[0] in text[0] for text in texts):
                problems.append('the "Added" status was drawn while the note is needed')
    elif not name.endswith('-scrolled'):
        problems.append('not offered at the supported width')   # The panel has room: it must be offered here.
    if adds and adds_label is not None and not any(   # The version Add adds, drawn whole in the panel (any window).
            text[0] == adds_label and panel[0] - 0.5 <= text[1] and text[1] + text[5].measure(text[0], text[3])
            <= panel[0] + panel[2] + 0.5 and panel[1] <= text[2] <= panel[1] + panel[3] for text in texts):
        problems.append('offered without the version it adds drawn whole')
    if name.endswith('-scrolled'):
        if not state.get('fab_scroll'):
            problems.append('the versions were not scrolled: the case proves nothing')
        if adds:
            problems.append('offered while the version it adds is scrolled out of view')
    if language == 'ar':   # Right to left: mirrored, and its rows in the order the shared wrap lays them out.
        if state.get('mirror') is None:
            problems.append('not mirrored')
        if run and adds:
            room = rects['footer'][2] - adds[0][2] - 42 * scale
            paint = run[0][5]
            if [text[0] for text in run] != canvas_rtl.rows(note, lambda t: paint.measure(t, 11), room):
                problems.append('rows out of reading order')
    row['problems'] = problems
    return row


def run_all():
    """Each language and case through the library overlay's own draw handler (``library_overlay._draw``: its layout,
    Fab panel, notice and right-to-left mirroring), the library pinned at its narrowest width."""
    import time
    from angelo_agent import library_overlay
    results = []
    window = bpy.context.window_manager.windows[0]
    area = max((a for a in window.screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)
    identifiers = [identifier for identifier in bpy.app.translations.locales]
    token = qa_look.current()
    state = library_overlay.state_for(area)
    try:
        with patch.object(look, 'BROWSE_MAX', look.BROWSE_MIN), patch.object(look.Painter, 'text', recording_text):
            for code, _name in setup_card.LANGUAGES:
                language = setup_card.resolve(code, identifiers)
                if language is None:
                    results.append({'language': code, 'problems': ['not built in']})
                    continue
                qa_look.apply(language=language)
                for name, license in CASES:
                    scrolled = name.endswith('-scrolled')   # 24 versions, the one Add adds scrolled out of view.
                    view = view_for(name.replace('-scrolled', '').replace('-after-added', ''), license,
                                    count=24 if scrolled else 4)
                    state.update(source='fab', fab_detail=True, fab_requested_item=ITEM, fab_generation=view['generation'],
                                 fab_scroll=20 if scrolled else 0, fab_pan=0.0, hits=[])
                    state.pop('notice', None)
                    if name.endswith('-after-added'):   # The add's outcome, still showing while this listing opens.
                        state['notice'] = ('Added QA Crate', time.monotonic())
                    library_overlay.open_overlay(area, mode='browse')
                    current['texts'] = []
                    # Versions taller than any view holds 12 of: 24 always scroll, whatever the window (a tall Mac
                    # window held all 24 in Arabic at 34 px, so the case scrolled nothing: 2.2.0 Mac gate).
                    tall = max(fab_overlay.ROW_H, area.height / (12 * chat_view.ui_scale())) if scrolled else None
                    with patch.object(fab_ui, 'snapshot', return_value=view), \
                            patch.object(fab_overlay, 'ROW_H', tall or fab_overlay.ROW_H):
                        with bpy.context.temp_override(window=window, area=area):
                            bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=1)
                        if not state.get('rects') or not current['texts']:
                            results.append({'language': code, 'case': name, 'problems': ['not drawn']})
                            continue
                        adds = fab_ui.will_add(view) if view.get('variants') else None
                        row = check(name, code, license, state, adds and fab_overlay_footer.version_label(adds))
                        if code in SHOTS and name == 'accept-fab-standard':
                            shot = 'fab-notice-%s.png' % code
                            with bpy.context.temp_override(window=window):
                                bpy.ops.screen.screenshot(filepath=str(OUT / shot))
                            row['screenshot'] = shot
                    results.append(row)
    finally:
        library_overlay.close(state)
        qa_look.restore(token)
    success = all(not r['problems'] for r in results) and len(results) == len(setup_card.LANGUAGES) * len(CASES)
    return success, results


def main():
    try:
        success, results = run_all()
        failed = [(r['language'], r.get('case'), r['problems']) for r in results if r['problems']]
        REPORT.write_text(json.dumps({'success': success, 'phase': 'complete', 'failed': failed, 'results': results}, ensure_ascii=False,
                                     indent=1), encoding='utf-8')
        print('FAB_NOTICE_WIDTH %s %d passes, %d failed: %s' % ('PASS' if success else 'FAIL', len(results),
                                                                  len(failed), failed), flush=True)
    except Exception:
        REPORT.write_text(json.dumps({'success': False, 'error': traceback.format_exc()}), encoding='utf-8')
        print('FAB_NOTICE_WIDTH ERROR', traceback.format_exc(), flush=True)
    bpy.ops.wm.quit_blender()


addon_utils.enable('angelo_agent', default_set=False, persistent=False)   # Its real draw resources (chat_view.register).
bpy.app.timers.register(qa_boot.gated(main), first_interval=1.0)
