.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
.. SPDX-License-Identifier: GPL-2.0-or-later

###########################
Localization (21 languages)
###########################

Angelo 1.0 ships its own interface in 21 languages: English (the source) and
``ar de es fr hi id it ja ko nl pl pt pt-BR ru sv th tr vi zh zh-TW``. Blender's own
menus and editors keep Blender's catalogues (``locale/po``, some only partly
translated: see "Limits"). Angelo's text lives in a separate catalogue set,
``locale/angelo``, compiled into a second text domain. This document is the
contract; ``locale/angelo/README.md`` is the working guide, ``GLOSSARY.md`` and
``glossary.json`` the agreed terms, ``REVIEW.md`` what a native reviewer checks
first. Every catalogue is machine-produced and marked as pending native review.

.. contents::
   :local:
   :depth: 1

How a string reaches the screen
===============================

There are four routes, and each has one correct spelling:

* **Blender widgets.** A literal (``text="Done"``, ``bl_label``, property names and
  descriptions, enum items) is translated by Blender itself. Blender looks an
  operator button's text up in the *operator's* context ("Operator"), everything else
  in the default context.
  Class text needs an entry in the template like any other message, and no mark says
  so. ``i18n/class_text.py`` reads it from the Python sources. The extraction takes every
  ``bl_description`` from there, because the struct Blender registers for a Python class
  carries no description and the RNA dump finds none; ``test_native_translation_class_text.py``
  fails on a label, tooltip or property text that is in neither Angelo's template nor
  Blender's catalogues. A registered class always states its tooltip. Where it sets no
  ``bl_description`` Blender registers its docstring in its place (``bpy_rna.cc``,
  ``bpy_property_substitutions``), so a note for developers became a tooltip and was
  translated: ``bl_description = ""`` states that there is none, and the same test fails on
  a registered class that leaves its tooltip to its docstring.
* **Text built at run time for a widget.** ``iface_("Connected to {name}", name=n)``
  (``tip_``, ``rpt_``, ``plural_``) from ``ui_text``, passed with ``translate=False`` so
  Blender does not look it up a second time. A constant shown later is marked with
  ``n_("...")`` where it is defined and translated with ``iface_(value)`` where it is
  drawn. An operator button given such text always passes ``translate=False`` (its
  lookup would use the wrong context). Data (object, model, provider and file names,
  conversation titles) is never looked up: it passes ``translate=False``.
* **Canvas text** (chat, cards, welcome screen, showcase, Media Studio):
  ``text(iface_("Accept"), ...)``. Nothing on a canvas is translated by itself.
* **Chat notices**: ``{"role": "system", **notice("Moved {x}", x=y)}``. The stored
  ``text`` is the English sentence; the canvas draws ``ui_text.display_notice``.
* **C++**: ``IFACE_``, ``TIP_``, ``RPT_`` and ``BKE_report``, through ``BLT_pgettext``.

Rules for the text itself:

* Whole sentences and templates with named placeholders; no fragment joining and no
  ``(s)``. Counted phrases use ``plural_(count, one, other)``. Blender's catalogues have
  no plural forms, so each CLDR category (zero, one, two, few, many, other) is its own
  entry under the message context ``plural:<category>``; a missing form falls back to
  ``other``, then to English, never to a wrong form.
* A sentence that names a control uses that control's exact label, so the translation
  can match it.
* Release notes quote every control by the label the app shows in each language, even where that label is
  Blender's word ("the Video tab" is ``fliken Videon`` in Swedish because Blender's catalogue answers first).
  ``locale/angelo/release_labels.json`` declares the labels each English note line quotes, with the context
  the app looks each one up in (``null`` for ``iface_``, ``"*"`` for a native menu or label, ``"Operator"``
  for an operator button, ``false`` for a name the line only mentions in prose). ``i18n/release_labels.py``
  (``cli.py release-labels``, pinned by ``test_native_release_notes.py``) resolves every declared label as
  ``BLT_pgettext`` does, Blender's catalogue first, and requires that exact text in each translated line. It
  refuses an undeclared line of the newest release and any catalogue label the English line quotes but the
  table leaves out, so a new note cannot skip the declaration. A label no catalogue translates in a language
  is reported, not required. In the newest release it also refuses a Title Case name that is no message but a
  label's first words ("Fit Collision" for Fit Collision Hulls), and reports, as an advisory warning (never a
  refusal in 2.3.0), a near miss of a multi-word label: the same words in another order, number or case ("Baked
  Material" for Baked Materials) or the label with one inner word left out ("Fit Hulls"). Regular plurals count
  (-s, -es, -ies, an acronym's -s); irregular ones ("Axes"/"Axis") do not. A name is exempt only where the line
  covers it with a known message, a catalogue label, a declared label or a product name, and a name opening with a
  product's name is not one. Measured on every release's notes before it was added (625 lines, one real near miss
  in 1.0.7). In translations, a line that declares a translatable control must contain that control's full
  catalogue text, so a translation that shortens it fails; a full occurrence elsewhere in the same translation
  masks a shortened one, and labels declared as prose or untranslated are not compared. A prefix check on
  translated prose (10,107 raw matches over 16 languages on the 625 lines: no Title Case to tell a label from
  prose) is not run.
* Product, engine, model and vendor names (``locale/angelo/product_names.json``: Cycles, EEVEE, V-Ray,
  TRELLIS, Seedance, ToonLab, Angelo...) stay as written in every language. The same command refuses a
  newest release-note line or an entry of Angelo's own catalogue whose translation changes one. A widget that
  shows such a name must not look it up in Blender's catalogue, whose messages mean other things (its
  "Cycles" is an F-curve modifier).
* The running app is **Angelo**: its Undo, interface, windows and jobs, and what it did or refused, never
  "Blender" ("Undo restore", "Angelo ended the render early", or plain "Undo"). "Blender" stays
  where it names something else: the Blender Python API, stock Blender and the settings Angelo imports from it,
  an upstream release, the Blender project, credits and licence, the file format and its terms, and a stock
  importer or exporter Angelo bundles. ``test_native_app_name.py`` checks every interface string Angelo words
  (the scanner's messages and widget literals, operator labels, untranslated English of UI modules, the notes of
  the release being built, Angelo's C++ text) against those contexts, and also Blender's own upstream text:
  every message of Blender's catalogues that names Blender and that the sources still show (Preferences,
  operators, reports, importers). Upstream text reworded to Angelo is listed in ``sources.EXTRA_MSGIDS`` so
  Angelo's catalogue translates it (Blender's catalogues know only the old wording). A reviewed exception outside
  the contexts, such as a Blender data-model term in an importer, carries ``app-name: <reason>`` in a comment on
  its line or the line above. Published release notes are a record and are not reworded; model-facing text is out
  of scope.

Model-visible text stays English
================================

Translation happens at display time only. Tool specifications, schemas, guidance,
observations, stored chat text, history, restore data and tool results are never
translated:

* A system or error chat row stores its English ``text`` and a template recipe,
  ``i18n: [template, fields]``. ``ui_text.clean_recipe`` is the single gate (JSON
  scalars, at most 16 fields and 16,000 characters, the row's redaction applied to
  string fields). A field may be one nested recipe of scalars, a translatable
  sentence (a ``display_text.Text`` passed to ``notice``, such as a refusal's
  reason), rendered first, so the row is translated whole; never deeper.
  ``stored_recipe`` ignores a recipe that no longer renders, in
  English, to the stored text, so a rewritten row shows its own text. The handoff to
  a model reads ``text``, or the row's ``model_text`` when it has one
  (``ui_text.model_notice``): text written for a model, such as what it must not
  repeat, is never the person's row, and never enters the catalogue.
* An error raised for the person carries ``display_text.Text`` (a ``str`` holding its
  template and fields) or ``studio_state.Templated``; ``str(error)`` is the English
  sentence that logs, tool results and stored errors keep.
* The modules a model reads (``sources.MODEL_FACING``) may not import ``ui_text``.
* ``test_native_translation_leak.py`` proves it with the pseudo-locale active for
  every lookup kind: every constant of the model-facing modules, the Codex plan tools
  and schema, and the plan schema are byte-identical to an English run (two fresh
  interpreters, one installing the pseudo-locale before importing the add-on); notices,
  errors and template errors keep English text while their display is translated;
  and the handoff and context-refresh seed carry no translated byte. The
  context-refresh notice is a display template in the controller, pinned word for
  word by the leak test. Localization therefore never changes an ``angelo_*`` tool
  contract or ``TOOLSET_VERSION``.

The Angelo text domain
======================

``locale/angelo/po/<language>.po`` compiles to
``datafiles/locale/<language>/LC_MESSAGES/angelo.mo`` beside Blender's ``blender.mo``
(``source/creator/CMakeLists.txt``, a loop beside Blender's own, globbed with
``CONFIGURE_DEPENDS`` so a new or changed catalogue rebuilds only the ``locales``
target). Blender's loader (``blentranslation/intern/messages.cc``) already accepted a
list of domains; ``BLT_lang_set`` passes ``blender`` and ``angelo`` and
``BLT_pgettext`` asks them in that order. Consequences: Blender's wording wins for a
message both define (Cancel, Preferences); Angelo's catalogue fills the gaps, including
languages Blender has translated only partly; Blender's catalogues are not extended, so
an upstream catalogue update merges with few conflicts. The one kind of edit is a correction
of a translation that tells the user something wrong (an Angelo catalogue cannot override
it, since Blender's answers first): each is pinned by
``tests/python/angelo_agent/test_native_blender_catalogue_fixes.py`` so an upstream refresh
cannot undo it, and offered upstream. Python and C++ read the same files. Only ``WITH_INTERNATIONAL=ON`` builds translate: ``blender_release.cmake`` (and so
``build_release_macos.sh``) sets it, the lite development build does not.

Runtime
=======

* Angelo follows Blender's language preference (Preferences > Interface > Language,
  also the Language list of the first-launch setup card, which shows each language in its own name). Canvases call ``iface_`` while
  drawing and nothing is translated at import, so a language change shows at once
  (the GUI suite switches languages in one session and returns to exact English).
* Languages map to Blender locales as in ``scripts/angelo/i18n/languages.py``
  (``pt`` is Portuguese (Portugal), ``zh`` Simplified, ``zh-TW`` Traditional).
* Fonts: the canvases draw with the macOS system font; Blender's glyph fallback
  supplies what it lacks from the bundled Noto fonts (CJK, Arabic, Thai, Devanagari).
  Coverage is measured, see "Glyph coverage".

Arabic and right-to-left text
=============================

Blender 5.2 has no bidirectional layout and no contextual shaping: its
``WITH_FRIBIDI``/``WITH_HARFBUZZ`` options exist but no source file uses them, and its
own Arabic catalogue is stored pre-shaped, in visual order. Angelo does the same:

* ``locale/angelo/src/ar.po`` is the reading-order text a translator edits;
  ``po/ar.po`` is generated from it by ``rtl_text.to_visual`` (``cli.py build-arabic``):
  joined presentation forms, runs reversed, ``{placeholders}``, Latin names, numbers and
  shortcuts kept left to right. The host test compares the generated catalogue with the
  reading-order source and verifies the format fields in the shipped text.
* A canvas cannot wrap visual text (the end of the sentence would land on the first
  row), so ``chat_view.wrap`` converts a right-to-left paragraph back with
  ``rtl_text.to_logical`` (an exact inverse), wraps it in reading order and returns
  visual rows. ``elide`` cuts at the end of the reading order, so a long Arabic label
  loses its last words, on the left. Raw Arabic typed by a person or written by a model
  is shaped and reordered the same way (``canvas_rtl.visual``), in every interface
  language.
* **Filled-in values are units.** ``ui_text`` fills an Arabic template in reading order
  and wraps each string value (a share, a path, a file or model name, a person's text;
  and each untranslated piece of ``ui_text.join``) in an isolate (``rtl_text.isolate``,
  FIRST STRONG ISOLATE ... POP DIRECTIONAL ISOLATE). ``rtl_text.to_visual`` lays an
  isolate out on its own, its neutral characters taking the value's first strong
  direction, and treats it as one character of that direction in the sentence, so
  ``\\server\share`` or ``/srv/a/b.blend`` keeps its slashes, brackets and dots in
  place. A value with no letter (digits, punctuation) is laid out as before, and a
  translated sentence filled into another stays text of the paragraph's direction. No
  isolate mark is ever drawn. Visual text cannot say where a unit was, so ``to_visual``
  remembers (``rtl_isolate``) the reading order of the lines it laid out with units: ``to_logical`` gives
  back the exact sentence, and ``to_logical(..., isolates=True)`` the marked form that
  wrapping (``rows_to_visual``, ``text_layout.two_lines``), ``elide`` and joins lay out
  again, reopening a unit cut between two rows in the same direction on the next row.
  A row with no right-to-left letter at all is still drawn left to right as before.
* **Format fields and literal text.** ``format_tokens`` keeps a brace field's full name,
  conversion and format spec together, including nested fields. A sign or unit written
  next to a field is part of the same unit, so ``~{count}…`` and ``{degrees}°`` keep
  their order when filled. A filled-in filesystem path uses a left-to-right isolate so
  Arabic folder names keep their position within it. Brackets, backticks and paired
  quotation marks keep Latin content and its punctuation together. Use visible
  quotes for leading punctuation in catalogue literals, such as ``«.ext»`` or
  ``«~/.settings/profile.ini»``. Wrapping and elision resolve Latin quotes on the
  complete line and carry that direction into any fragment of a split pair. The visual
  catalogue uses shaped text without adding direction marks.
  The attachment approval formatter records the inserted filename's bounds and its
  adjoining template affixes in reading order. It carries these offsets into the
  title layout, including for left-to-right titles. In bidi layout, the affixes
  surround a child isolate for the filename, so a quote inside the filename stays
  inside the field. Isolate characters in the filename itself have a visible
  escaped spelling. The last header row keeps the longest suffix that fits with
  the affixes still on that row. Wrapping and suffix cuts share the cluster
  boundaries in ``text_layout``, including a conservative rule for virama
  conjuncts based on Python's bundled Unicode combining data.
* **Numbered native reports.** C reads unnumbered printf arguments in the template's
  stored order. Authoring checks and ``cli.py apply`` require unnumbered directives
  in ``src/ar.po``. The Arabic build numbers directives where visual order changes
  their positions. ``positional_consumers.json`` lists the audited native report and modifier
  paths. ``BLI_vsnprintf_positional`` handles those formats on Windows and POSIX.
  ``positional.py`` checks the same grammar, argument types and per-argument format
  specs for both shipped Arabic catalogues. Up to 32 arguments and 64 directives
  including literal percents are supported. A rejected format is copied literally
  before an argument is read. The native report probe records both the Arabic Action Slot
  warning and its filled English field from one stored report in ``report-untranslated.json``.
  **Guard limit:** ``test_native_rtl_printf`` finds each audited call by the first 30
  characters of its msgid and accepts the formatting call named in the lines before it, so
  an English log call with the same prefix placed before the translated report can satisfy
  it. Nor does it cover the two Light Linking call sites where ``WM_global_reportf`` formats
  the plural keys ``%d objects not linked: …`` and ``%d collections not linked: …``; those
  keys are checked in the catalogues and at their Outliner and Move/Link call sites. Review
  such call sites by hand until the guard matches the whole argument and the formatter's own
  body (review-ag1-0334).
* **Named brace fields.** ``str.format`` and fmt fill automatic ``{}`` fields in
  stored order, so a translation can't reorder them and a visual-order catalogue
  swapped them. An Angelo message has at most one unnamed ``{}`` field, and no field
  whose order can't be checked (automatic mixed with numbered, or a positional field
  nested in a spec): name them (``{frame}``, ``fmt::arg`` in C++) or number them
  (``validate.unnamed_fields_problem``, every Angelo catalogue; Blender's own catalogues
  keep upstream's msgids). A width or precision nested in a spec is always named
  (``{value:{width}}``); numbering it is not enough. A field's name is a plain name or
  number and its spec holds no right-to-left character or line break, which the layout
  would read as prose. A printf or plain message's braces are prose and never read as
  fields. Stated limit: a field named with other characters (``{file-name}``, which
  ``str.format`` fills from ``**{"file-name": value}``) is read as prose too, so a
  translation that drops it is not caught; no Angelo message uses one, and a new
  message names its fields plainly. The build never numbers
  brace fields. The validator compares each field occurrence's argument and spec
  (``validate.brace_problem``), and every field as ``str.format`` reads it, nested ones
  included, on both sides (``validate.grammar_problem``); the check reads each built
  Arabic line back (``catalogs.brace_reads``).
  Blender's own right-to-left catalogues (``locale/po``: ar, fa, he, ur) are laid out by
  fribidi upstream; ``test_native_rtl_catalogue_braces`` reproduces that layout to find
  each field's place: swapped fields are numbered in the stored line, fields the layout
  broke are restored or the entry cleared, and msgids stay upstream's. The layout says
  where each reading-order field is stored, which is its argument only while the
  translation keeps the English order; where its word order differs, the argument comes
  from the field's role at the caller and is pinned in the test (``ROLE_ORDERS``). A run
  of Blender's ``cleanup_po`` would clear numbered translations, so the test also keeps
  every rewritten entry translated.
* **Mirroring** (``canvas_rtl.py``). In Arabic, the chat (messages, cards, popovers,
  hover and focus states), the welcome screen, the showcase and the notice cards (update
  notice, What's New, crash dialog: ``card_host``) draw between
  ``canvas_rtl.begin(width)`` and ``end()``, which put a mirror on the GPU matrix: every
  shape, stroke, ring and icon lands mirrored with no change to the layout code. Text
  and pictures are drawn upright at the mirrored place (``upright``), which
  right-aligns text; scissor rectangles are mirrored by hand (``scissor``, which also
  scales and puts each edge at its nearest whole pixel: ``pixels``); input
  mirrors the pointer's x before hit-testing (``pointer_x``). Left-to-right languages
  touch no GPU state. Not mirrored, deliberately: the composer's typed text, selection
  and caret (a left-to-right text field like every Blender field), and the welcome
  screen's small diagrams of Blender's real, unmirrored screen. A notice card's scrolling
  box whose content has no right-to-left text (the English crash report, release notes)
  keeps its left-to-right layout (``card_draw``).
  The Library overlay (search pill, results, docked browser, Angelo and Fab sources:
  ``library_overlay``) mirrors as a whole too: its thumbnails, Fab pictures and the raven
  mark are drawn upright (``Painter.picture``), its grid scissor is mirrored
  (``Painter.clip``), the free span between the toolbar and the sidebar is mirrored
  before layout (``free_span``) so the docked browser never lands under the sidebar,
  the search caret follows the text's reading direction (``caret_offset``) and input
  hit-tests the layout point (``layout_point``, about the axis the last draw kept);
  C's consent regions are told they are mirrored. The live view's label chips mirror
  as well; the live picture never does.
* **Every surface says how it reads right to left.** Each pixel-space draw handler the
  add-on registers is listed in ``test_native_canvas_rtl_surfaces.SURFACES``: mirrored
  (paired ``begin``/``end`` and a pointer mapped back), drawn in a region Blender places
  and doesn't mirror (Asset Shelf, Asset Browser, render window), anchored to a point
  (a scene position, a drag, a control C recorded), drawing nothing, or a named pending
  gap with its branch. An unlisted handler fails the test, so a new overlay can't ship
  drawn left to right only. The Sessions panel (``session_rail_draw``) mirrors as a whole:
  its placement means start and end (the column at the screen's right, a strip's sessions
  from the right), its obstacles are mirrored before layout (``session_rail_place.obstacles``),
  its session pictures read upright, a strip's swipe follows the mirrored order and its
  input hit-tests the layout point; its minimized round button keeps Blender's top right,
  beside Blender's own unmirrored navigation gizmo.

Hindi and Thai
==============

Blender draws one glyph per character, with no shaping engine, in every script.

* Thai needs no reordering: vowels that precede a consonant are already stored first.
  Above- and below-base vowels and tone marks are separate characters drawn at the
  position the font gives them without GPOS mark positioning; stacked marks can sit
  too close or overlap. Text is readable.
* Thai has no spaces between words and Blender no dictionary to find them, so the Thai
  catalogue marks word boundaries with ZERO WIDTH SPACE (U+200B, drawn as nothing by
  every bundled font) and ``text_layout.line_break`` breaks there as after a space.
  Without the marks a canvas breaks between any two characters (a short label can
  leave one consonant on its second line). ``validate.break_problem`` rejects a
  misplaced mark. Blender-native widgets do not wrap; they clip as for every language.
* Devanagari needs shaping that Blender cannot do: conjuncts do not form (a consonant
  cluster shows its virama), and the vowel sign ि (U+093F), stored after its consonant,
  is drawn after it instead of before. Words remain recognisable, but the text is
  visibly unshaped. Blender's own Hindi catalogue (4% translated) has the same limit.
* Glyph coverage, rendering and screenshots are in "Glyph coverage" and
  "Verification".

Glyph coverage
==============

``scripts/angelo/i18n/measure_coverage.py`` draws every distinct character of each
shipped catalogue with each font that can draw it, Blender's fallback switched off,
into a CPU image, and compares it with the font's ``.notdef`` glyph.

Measured on the full-feature macOS arm64 build: **no character of any of the 20
catalogues lacks a glyph.** Distinct characters outside ASCII, and the font that draws
them:

========== ========== =========================================================
Language   Characters Drawn by
========== ========== =========================================================
ar         139        Noto Sans Arabic 130 (presentation forms), system font 9
hi         70         Noto Sans Devanagari 60, system font 9, Noto Sans Bengali 1
                      (the danda ``।``, shared by both scripts)
th         65         Noto Sans Thai 56, system font 9
ja         582        Noto Sans CJK 576, system font 6
ko         513        Noto Sans CJK 504, system font 9
zh         757        Noto Sans CJK 748, system font 9
zh-TW      743        Noto Sans CJK 736, system font 7
ru         72         system font (Cyrillic)
vi         95         system font (precomposed Latin with diacritics)
others     9-27       system font (Latin with diacritics)
========== ========== =========================================================

The fonts are Blender's bundled fallbacks (``release/datafiles/fonts``); the system
font is the macOS font the chat canvas loads. Without it (``--no-system-font``, as on
Windows and Linux, where the canvas draws with Blender's interface font) the result is
the same: Inter takes the system font's share and nothing is missing.

Font ownership and the fallback stack
=====================================

Text is drawn on more than the main thread (render stamps, the compositor's String to
Image node, Sequencer text strips, 3D text objects, generated color grids), so every font
has one owner (``source/blender/blenfont``, contract in ``BLF_api.hh``):

* **The fallback stack is fixed for the session.** Blender's bundled fonts (the default
  proportional and monospaced fonts, then everything in the ``fonts`` folder) are loaded
  once, at the interface's first font load, as the stack's own copies, and stay until exit.
  Only these copies are glyph fallback candidates, and no thread draws with one as its own
  font, so a fallback lookup on one thread never resizes a font another thread is using, and
  no candidate or cached glyph disappears under a lookup. **The stack's membership is decided
  once per session: fonts added to or removed from the fonts folder while Angelo runs are
  picked up at the next start**, like Blender's other bundled data (upstream Blender rebuilt the
  stack on every Text Rendering or theme change). A fonts folder that is missing or incomplete
  at that first load stays so until the next start. The files stay the stack's backing: a stack
  font's file deleted or replaced while Angelo runs can still change or lose its glyphs once
  FreeType reopens it (listed for after 2.2.0).
* **The interface owns its own fonts.** It loads private copies of its UI, monospaced and
  render-stamp fonts and, on a reload, loads the replacements before it releases the
  previous ones; the first usable UI font (opened and sized first) is moved into font ID 0 in
  one step, so ID 0 (Python's default, Angelo's own text measurements) is always the interface
  font, and a replacement that cannot be used keeps the previous font. Only at a first start
  with no usable font at all is ID 0 empty.
* **A unique font is its caller's** (``BLF_load_unique`` and friends: the stamps, String to
  Image, Sequencer strips, VFont outlines, font-file previews, the color grid): no lookup by
  path or name shares it and nothing but its owner releases it. A script's ``blf.load`` font
  survives interface reloads (``BLF_SCRIPT_OWNED``) and is released by ``blf.unload``.

Kept as in Blender: a script that loads one of the bundled font files by its own path gets
a shared copy (never the stack's), which other scripts loading that path also use.

Limits (all documented, none silent)
====================================

* Blender's own catalogues are partial for some of the 21 languages (percentages in
  ``locale/languages``: Hindi 4%, Thai 5%, Dutch 7%, Indonesian 21%, Arabic 23%, German
  35%). Blender's menus and editors stay English where Blender has no translation;
  Angelo's own text is complete in all 20. Blender's catalogues are Blender's to
  complete upstream; Angelo only corrects wrong translations in them (see above).
* Blender-native widgets (menus, Preferences, the Properties editor, operator dialogs)
  are not mirrored by Blender; they draw Angelo's Arabic shaped and in visual order,
  left-aligned. A native label too long for its widget is clipped on the right, which
  for Arabic is the beginning of the sentence (Blender's own Arabic has the same limit).
* Typed text in Blender's own text fields and in the composer is not shaped or
  reordered for Arabic.
* Media Studio's editor is not mirrored in Arabic; its text is shaped and wrapped in
  reading order.
* Hindi and Thai: see "Hindi and Thai".
* Provider, server and model text is shown as received, in the language it came in;
  fixed frames around it are translated, the detail is not.
* Machine translation: ``locale/angelo/REVIEW.md`` lists what a native reviewer should
  check first, per language.
* **Hindi shaping.** The visible defects are the pre-base vowel sign and conjuncts. The
  first could be reordered in the shipped catalogue as Arabic is; conjuncts need a
  shaping engine (HarfBuzz in BLF), which is a Blender-wide change.
* **Tab names have no context.** Blender draws sidebar tab names (``bl_category``) with
  ``IFACE_`` in the default context, so Blender's wording wins for "Flow" (Vietnamese
  shows its physics term). A per-panel context for tab names would be a Blender change.
* **Tall marks in tight rows.** The approval card's title sits close to the card's top
  edge in every language; Thai and Devanagari marks above the line touch it.

Verification
============

Host tests (``run_host_tests.py``, no Blender):

* ``test_native_translation.py``: the bypass scanner over every UI module, startup
  script and chat notice; every marked and native literal is in the template, once,
  without padded fragments; text Angelo adds to Blender's own UI scripts
  (``sources.SHARED_PYTHON_FILES``: Preferences, the top bar and Help menu, the URL
  presets, splash and About) is in the template unless Blender's catalogues know it; the 20 catalogues are complete, keep placeholders,
  key combinations, line breaks and product names, cover every plural category of
  their language, are marked machine-produced and never fuzzy; Arabic ships in
  Blender's visual form; the second text domain is wired.
* ``test_native_translation_leak.py``: the pseudo-locale leak proof above.
* ``test_native_notices.py``: notice recipes on emit, save, load and display.
* ``test_native_recovery_notices.py``: a row's ``model_text`` reaches every model reader
  and never the person's row or the catalogue.
* ``test_native_canvas_rtl.py``: what is mirrored and what stays upright, paired
  ``begin``/``end``, pointer and scissor mirroring, Arabic wrapping and eliding.
* ``test_native_canvas_rtl_surfaces.py``: every canvas surface is classified; the mirrored
  ones pair ``begin``/``end`` and map their pointer; the Library overlay's pictures,
  scissors, free span, caret and hit-tests follow the mirror.

On the full build (``build_release_macos.sh``):

* ``test_blender_translation.py`` (GUI, ``run_native_suites.py --gui --include
  test_blender_translation``): one process walks English, the chosen languages
  (``ANGELO_L10N_LOCALES``, Blender locale ids; default ``ja_JP,ar_EG,de_DE,zh_HANT``)
  and English again, switching the interface language at runtime; per language it
  captures the empty chat's connect card, the welcome screen, Preferences > AI
  Providers, a conversation with a notice, an error and a script approval card, and
  the crash dialog, What's New and the update notice (``translation_cards.py``), and
  checks that catalogue text reached Python, that the RTL flag matches and, in
  Arabic, that the pointer at a button's mirrored place reaches it, on the chat and on
  the crash dialog.
  ``ANGELO_L10N_PSEUDO=1`` runs the pseudo-locale (``⟦ ⟧``, accented, 40% longer):
  English on a canvas means a bypass, clipping means a translation of that length
  would overflow.
* ``measure_widths.py`` and ``measure_coverage.py`` (``--background``). On the
  full-feature macOS arm64 build, most messages ``measure_widths.py`` flags (wider
  than the English by more than their budget) are sentences that wrap (Japanese 144,
  Russian 71, the other languages 0-21); the screenshots show no button or tab
  overflowing.

Pass the languages outside the default set (for example Hindi, Thai and Vietnamese) in
``ANGELO_L10N_LOCALES`` as well, and read every screenshot: Hindi shows the unshaped
Devanagari described above, and Thai, with its word breaks, wraps between words.

How to add a string
===================

1. Write the English as a whole sentence or a template with named placeholders.
   Choose the route from "How a string reaches the screen": a literal in a Blender
   widget, ``iface_``/``tip_``/``rpt_``/``plural_`` for built text, ``n_`` for a constant
   drawn later, ``notice`` for a chat row, ``file_text`` for text that leaves the
   interface as a file's name or contents (reading order, never the visual form; Blender's
   extractor does not know it, so ``extract_pot`` reads it in every module). Text a model
   reads is never wrapped.
2. Run ``python3 scripts/angelo/i18n/cli.py scan`` (no findings), or the host test.
   Deliberately English text in a UI module carries ``# i18n: <reason>`` on its line.
   A new add-on module that draws must be added to ``sources.UI_MODULES`` (or
   ``NON_UI_MODULES`` with a reason); the host test says so.
3. Refresh the template and catalogues ("How to update catalogues").

A new string arrives untranslated: the scanner and the template test fail until it is
wrapped and extracted, and the catalogue test until all 20 languages translate it.
New Thai text needs its word breaks (``locale/angelo/README.md``, rule 8); without
them it still wraps, but between any two characters.

How to update catalogues
========================

.. code-block:: sh

   # 1. The template, inside an app whose add-on is this checkout's (a development app links it).
   Angelo.app/Contents/MacOS/Angelo --background --factory-startup \
     --python scripts/angelo/i18n/extract_pot.py
   # 2. Merge it into every catalogue: new messages arrive empty, removed ones become obsolete (#~).
   python3 scripts/angelo/i18n/cli.py update
   # 3. Translate the empty entries, per language, in work files a translator (person or model) fills:
   python3 scripts/angelo/i18n/cli.py hints ja > work/ja/blender_wording.json
   python3 scripts/angelo/i18n/cli.py chunks ja work/ja      # chunk-NN.json: messages still empty
   #    ... write chunk-NN.out.json (a list of strings, same order) following GLOSSARY.md ...
   python3 scripts/angelo/i18n/cli.py apply ja work/ja       # validated merge; rejects broken entries
   # Arabic: chunks/apply write src/ar.po (reading order); then
   python3 scripts/angelo/i18n/cli.py build-arabic
   # 4. Validate and measure.
   python3 scripts/angelo/i18n/cli.py check --warnings
   python3 scripts/angelo/i18n/cli.py coverage
   scripts/angelo/build_release_macos.sh                    # compiles angelo.mo (locales target only)

The extractor runs Blender's own Python extractor on the UI modules only and takes
explicit marks from every other non-model module; it drops what Blender's extractor
makes up rather than finds (lookup keys inside a translated argument, joined literals
of one argument) and prints them, and spells the default context one way, so each
message is listed once.

Native review
=============

Review goes language by language, starting with the items in ``REVIEW.md``. A reviewed
language changes its header's ``X-Angelo-Translation`` field to name the reviewer and
the date; the host test still requires the field.

``register.py`` records each language's form of address and reports common departures.
``validate.check_entry`` applies it when checking or importing translations and passes
the English message as evidence for an imperative that can also be a description.
Clause starts, including after conjunctions, count when the sentence supports that
reading. A first-person German clause suppresses imperative matches that could be the
speaker's verb. Familiar pronouns still count, including French ``t’`` and ``t'``
before a verb. ``test_native_translation_register.py`` covers both catalogue domains.
For Blender tooltips, the checker treats ambiguous
imperatives as descriptions.

GUI suites in another language
==============================

A GUI suite's German or Arabic variant proves that language only if its pictures were drawn
in it. A suite changes the interface language or scale only through
``tests/python/angelo_agent/qa_look.py``: ``look(language=..., scale=...)`` or
``apply``/``restore``. Each one records the starting look and puts it back, so "back to normal" is the
variant's language, never a fixed ``en_US``. ``test_native_gui_look_pin.py`` fails a
direct assignment to ``view.language``, ``use_translate_interface`` or ``ui_scale`` in a
``test_blender_*``/``qa_*`` file; its ``RATCHET`` lists the files that still have some
(2.2.0), and a count may only go down. To run window suites in a language, pass
``run_native_suites.py --language ID`` (or ``ANGELO_QA_LANGUAGE``) with one of the app's own
ids (``ar``, ``de``, ``zh_HANS``, ``pt_BR`` …; a region form such as ``ar_EG`` reads as its
language): each window suite starts in that language, as a person's preference would.
A variant may name its own (``Variant.language``, or an id among its env values). In such
a run ``qa_capture_looks.py`` records every screenshot's drawn language
(``capture-looks.jsonl`` in the QA folder) and the run fails for any capture drawn in
another language than its file name names (``-de``, ``_ar_EG``, ``-zh_HANS``) or, without
one, than the run's.
