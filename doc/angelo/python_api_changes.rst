Python API changes
==================

What Angelo changes in Blender's Python API, by release, for add-on and script authors. The person-facing release
notes (``CHANGELOG.md``) carry only what a person notices; the exact names are here.

4.0.0
-----

* ``Object.shape_key_add(name=..., from_mix=...)`` (and the ``OBJECT_OT_shape_key_add`` operator) now initialize
  newly added non-Basis relative shape keys to ``value = 0.0`` (clamped to ``[slider_min, slider_max]``) instead of
  upstream Blender 5.3's ``1.0``. This matches Blender 4.x and prevents newly created or imported morph targets
  (such as PMX expressions) from activating simultaneously at full weight. Scripts that expect a newly added key to
  start active should set ``key.value = 1.0`` explicitly.

2.3.0
-----

* ``Operator.session_uid``, ``Space.session_uid`` and ``Modifier.session_uid``
  identify a live instance for the session. A temporary collection importer or
  exporter belongs to its draw block. Properties and Preferences search panels
  can see a temporary editor copy for a single search pass. Retained Python
  wrappers of those operators and editor copies raise ``ReferenceError`` after
  their owner retires them. A subsequent allocation gets a fresh number.
* ``Window.tooltip_font_style()`` reads the global tooltip style on the main thread, including in background
  mode. It returns the font size in points, character weight, UI font ID, the bold and italic flags, and the
  font reload revision, so rows a script prepared under an older font compare as stale. It returns six zeros off
  the main thread or when the global style is unavailable.
* Reloading the Interface Font or Monospaced Font invalidates native text wrapping. An open stock tooltip
  remeasures its bounds and line heights before painting in its own window, with the original hover still active.
  Known limit: open popups — both retained non-refreshable popups (``can_refresh=false``) and refreshable panel
  popovers (whose layout rebuild requires ``RGN_REFRESH_UI``) — rewrap multiline labels and Markdown in place across
  a scripted Interface Font reload without resizing the popup or updating neighbouring control bounds or Markdown
  link hit rects; reopening the popup or popover lays it out afresh.
* ``Window.tooltip_resize_simulate(width, height)`` requests a native client resize in the units used by
  ``Window.width`` and ``Window.height``, before drawable pixel scaling. It requires the main thread,
  ``--enable-event-simulate`` and a native window. It returns False if a precondition fails, including in
  background mode. Otherwise it returns the platform backend's result. A size change can arrive later.
* ``Window.event_simulate(..., use_native_queue=True)`` opts into native motion coalescing and sets the
  window inactive at enqueue time for ``WINDOW_DEACTIVATE``. It requires ``--enable-event-simulate``.
  A move awaiting dispatch can become ``INBETWEEN_MOUSEMOVE``. A move already in dispatch keeps its type
  and can supply the previous coordinates to a move queued by a handler.

Confined agent scripts are refused for these calls.

2.2.0 was never published: its changes ship in 2.3.0 too:

* ``gpu.state.scissor_test_get()`` (whether the active framebuffer's scissor test is on, as requested) and
  ``gpu.state.color_mask_get()`` (the colour channels written, red, green, blue, alpha), the getters beside
  ``scissor_test_set`` and ``color_mask_set``. Both need a GPU context current on the calling thread; the
  scissor test belongs to the active framebuffer and changes when another one is bound.
* Actions may hold several animation layers (doc/angelo/animation_layers.rst): ``ActionLayers.new`` no longer
  refuses a second layer and makes the new layer active; new ``ActionLayers.active``, ``active_index`` and
  ``move(layer, to_index)``; ``ActionLayer.influence`` and ``mix_mode`` (upstream's, enabled), ``mute``, ``solo`` and
  ``keying_anchor(slot, data_path, index)`` and ``anchor_value(id, slot, data_path, index, frame)``;
  ``ActionLayers.merge_down(layer, frame_start, frame_end, step=1)`` (a refusal raises ``RuntimeError``; the merged
  layer's reference is invalidated, as after ``remove``) and ``flatten(frame_start, frame_end, step=1)`` (Merge All in
  one pass; references to the layers it removes must be discarded by the caller). Layer names are unique within an Action: ``ActionLayers.new`` and a
  rename add a numeric suffix (``Layer.001``). ``ActionStrip``-level access is unchanged.
* ``bpy_extras.anim_utils.action_get_channelbag_for_slot`` returns the active layer's channelbag (with several layers,
  only the active layer's), and ``action_ensure_channelbag_for_slot`` ensures it on the active layer;
  ``action_is_layered(action)`` is new. ``bake_action`` into an Action with several layers raises ``RuntimeError``
  (merge first, or bake into a new Action), and Bake Action reports it. With one layer, all behave as before.
* ``Window.tooltip_request(text, rect, immediate=False)`` queues the window's tooltip beside a hovered control.
  Pass the control's painted x, y, width and height in window device pixels. Call from the control's region on
  every draw while hovered. The request is withdrawn when the region draws without it, becomes invisible or is
  removed, or when the pointer leaves or the screen or window goes away. The window checks that the requester is
  still visible before opening. The event loop opens the tooltip after Blender's delay, or as soon as it handles
  an immediate request. The event loop also starts with a fresh tooltip state when switching between a stock tip
  and a canvas tip. Empty text withdraws a matching request from the same region.
  A press closes and suppresses renewal of that same hover until the pointer leaves or the region stops asking.
  Deactivating a window cancels its open or pending request. Fresh pointer motion after activation redraws the
  region under the pointer, including in global areas such as the Top Bar. Gestures, NDOF events and window-wide
  tooltip clears cancel the outstanding request. Stock hover cleanup during a region crossing or menu dismissal
  can retire the stock tooltip while its canvas replacement is queued. This includes leaving an untouched color
  picker with Menu Close Leave enabled. Explicit acceptance or an edited picker's exit clears the queued request.
  A change in drawable size, DPI or font revision recalculates placement on renewal.
  Known limit: the font revision advances only when Preferences reloads a font. Replacing a font file on disk
  at the same path without a reload keeps the old metrics until the next reload.
  The padded bubble sits wholly beside the anchor or stays closed when no side can hold it.
  True means the window takes ownership of the request, including a queued or suppressed hover. On False the
  caller can paint a fallback. Keyboard focus uses a canvas tip directly.
  Confined agent scripts are refused.
* ``Window.tooltip_measure(text)`` returns the rendered width of one visual row and the usable row width, both in
  window device pixels. Measure in the window's own draw context, where Blender has set the window's interface
  scale, and pass an empty string for the width budget alone. Calls outside the owning region draw return two
  zeros, including calls from a timer with a window context override. Confined agent scripts are refused.
  Canvases break logical text with these metrics and pass the prepared visual rows separated by newlines. The
  tooltip draws each row once, left-aligned. The native renderer checks the available width and height at open.
  Known limit: Python's row preflight uses a coarse upper bound derived from window height and tooltip font points,
  which can exceed the native tooltip font's actual vertical row capacity (``(window_px_y - 2 * pad_y) / lineh``).
  A tall custom tooltip under Python's row cap but over that native row capacity is accepted when queued (so the
  canvas skips its in-region fallback) and rejected by the native timer at open time, leaving no tooltip shown.
* ``Window.tooltip_rect()`` returns the x, y, width and height of the painted bubble of any open window tooltip, in
  device pixels with its shadow excluded. Four zeros mean the window has no open tooltip.
* ``AssetShelf.angelo_own_empty_state(shelf)``, an optional classmethod of a registered asset shelf type: return True
  where the type draws its own empty state for that live shelf, using its library and catalog tab. Blender leaves
  out its stock empty hint there. The empty Current File shelf keeps the stock hint.
* ``Region.angelo_is_visible``, read-only boolean backed by ``ED_region_is_visible``: Blender's evaluated visibility
  for drawing and input (False when hidden, ``RGN_FLAG_TOO_SMALL``, poll-failed, or hidden with its previous region,
  even while ``width``/``height`` still hold positive pixels).

2.0.0
-----

* Passing None to a pointer parameter that cannot take it (for example WindowManager.fileselect_add, collection
  unlink, a node's poll) now raises a TypeError instead of crashing; the tracking and Grease Pencil layer-group
  active properties accept None to clear; Mesh/Curves/Lattice/GreasePencil.unit_test_compare and popup_menu_pie's
  event are required.
