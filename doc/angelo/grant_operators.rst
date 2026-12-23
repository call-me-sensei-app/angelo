Only the person grants
======================

Every Angelo operator or setting that grants, widens or consents to anything takes effect only from the
person's own click, never from a script, an add-on or a keymap entry (``grant_guard``). Found by the Copy setup
break-it review (2026-11-14, M1): any Python, an agent script running without review included, could call
``bpy.ops.angelo.external_app_copy_setup(app="other")`` or Connect and give an outside app access with every
default level.

The rules
---------

A guarded operator (``grant_guard.guard(...)`` at the end of the module that defines it, a statement rather than
a decorator so a class read from its source alone is just its body) runs its body only when all of these hold:

* **No agent script is running**, whichever tool runs it (``grant_guard.script_running``: see "One signal"
  below).
* **Not in background mode**, where no person is. The exception is an operator that also takes Angelo's own
  automatic decision (``auto``: Approve, applying an approved step), with an automatic token from the chat's Auto
  policy, a headless session or a worker (``grant_guard.automatic``).
* **The person's click**:

  * a fresh, single-use token that Angelo's own click paths mint as they run the operator: the AI Providers page
    (``providers_page_host.act``), the chat canvas (``chat_view.dispatch_action``), the chat bar's + menu
    (``chat_add_nav``), the welcome card, the connection sheet and the review card (``grant_guard.clicked``);
  * or an ``invoke`` that Blender runs for a click on one of its own buttons or menu items (LEFTMOUSE, Return, Space);
  * or an ``invoke`` that opens the operator's own dialog or file browser, where the person confirms or nothing
    happens.

  A direct ``bpy.ops`` call has none of these, so it is refused with a message, and nothing changes.
* A guarded call that passed may run other guarded operators (Approve applying its step) and change widening settings.

**Narrowing needs no click, but never comes from agent code's ledger writes.** Decline, Stop, Cancel a job, Ask
before changes, Read only, Fast off and the engine link off need no ticket.
What the ledger holds (approvals, approval modes, script trust, Always allow scripts, allowed script files) changes
only from the person, Angelo's own code or an add-on: C refuses an agent script's write to it in either direction
(the Fusion audit, 2026-11-15, G2), so a script can no more withdraw an approval than give one, and a narrowing that
writes the ledger fails as a whole when a script asks for it (``angelo.narrow`` reports it and changes nothing). An
operator that does both says when it widens (``widens``).

**Narrowing the person's accounts, sign-ins or consents is refused to agent code.** Team sign-out, cancelling a team
or native sign-in or a quick connect, removing a connection, disconnecting an outside app and forgetting its allowed
script files grant nothing, so the person and Angelo's own code use them without a ticket. Agent code changes none of
them, in either direction (the G2 ruling): they are ``grant_guard.ACCOUNT_OPERATORS``, which C refuses while a script
runs as it does the grant operators, and the functions behind them are entries.

**Settings that widen** (``grant_guard.setting``) change only from the Preferences editor's own checkbox or inside
a click path or a guarded operator, never while an agent script runs or in background mode. A refused change leaves
the setting as it was; narrowing is taken from the person and Angelo's own code, while agent code changes no
preference or keymap at all (the confinement refuses, in C, every write to Preferences, add-on preferences and key
configurations, and their operators; ``script_confinement.rst``). These are ``allow_local_cli``, ``helper_standing_consent``,
``reuse_codex_login``, ``codex_path`` and ``claude_path`` (a program Angelo runs). Always allow scripts keeps its
own guard (``trusted_scripts_ui.always_allow_set``).

Entry points
------------

What a guarded operator does is done by a function behind it, which a script
could call without the operator. That was the share-link break-it's class
finding (2026-11-14): a click and script check only in the operator's
``execute``, while ``publish`` checked nothing.

So each such function is wrapped too (``grant_guard.entry``, at the end of the
module that defines it, so every caller gets the guard). It refuses while agent
code runs on that thread (``grant_guard.inside_agent_code``: confined code, a marked
agent script, or the modal callback of an operator an agent script started, which C
runs unconfined but tags, read as ``script_confinement.agent_modal``), with
``grant_guard.Refused``, which a caller reports as itself and never as a
policy's or a file's refusal. A conditional one (``widens``) refuses only when
it widens:

* access turned on (``external_clients.write_access``);
* scripts trusted (``set_trusted_scripts``);
* Always allow scripts turned on (``always_allow.set_enabled``);
* a sign-in or a key (``NativeAuthentication.start``);
* a chat's options (``set_options``, ``chat_settings.options_widen``): Auto,
  Fast on, or a new model or effort widen; Ask, Read only, Fast off and an
  unchanged value narrow, as the operators that set them do.

Inside agent code, every argument the condition reads must be a plain built-in
value (``grant_guard.PLAIN``). It is read once, and the body gets that same
value, so a value that answers differently when read again cannot pass as
narrowing and then widen. A condition that raises refuses.

The entries:

* external access: ``AppRegistry.connect`` and ``set_levels``,
  ``external_copy.copy_setup``, ``external_setup.connect``,
  ``third_party_mcp.disable_addon``, ``grant_guard.commit_setting`` (commits a widening preference through
  ``setting_allowed`` using a non-granting ``prop.<name>`` C dialog ticket; C's ``Authority::take_grant``
  refuses ``prop.*`` and ``deferred.*`` tickets in ``grant()`` so they never open ``Scope::PERSON``);
* chat settings and approvals: ``Controller.set_options``, ``approve_tool`` and
  ``execute_tool``, also a worker's (``MirrorController``);
* connections and keys: ``ConnectionStore.add``, ``ui.choose_model_connection``,
  ``ui.prepare_controller``, ``saved_keys_ui.load``, ``EndpointSheet.submit``;
* sign-ins: ``quick_connect.start``, ``TeamAccount.begin_sign_in``,
  ``fab_ui.run_connection_request``;
* spending: ``flow_host.start_run``, ``studio_ops.start_job``,
  ``StudioLibrary.configure_enhancer``, ``enhance_native``, ``enhance_gemini``,
  ``ai_render.start``, ``shot_capture.start``;
* code from elsewhere: ``settings_import_ui._run_import``,
  ``engine_link_assets.install_plugin``, ``engine_link_ui.turn_on``,
  ``engine_setup.set_up``;
* accounts, sign-ins and consents, refused inside agent code whatever they do:
  ``TeamAccount.sign_out`` and ``cancel_sign_in``, ``NativeAuthentication.cancel``,
  ``quick_connect.cancel``, ``ConnectionStore.remove``, ``AppRegistry.disconnect``,
  and ``external_setup.disconnect``.

``test_native_grant_operators`` maps every audited operator to its entries
(``ENTRY_FOR``). It requires each mapped entry to be guarded and runs every
entry under ``agent_script``, so none runs.

Audit (2.0.0)
-------------

``test_native_grant_operators`` holds this list as ``AUDIT``, and requires the guarded operators to match it exactly.
It runs each one: a direct call, a script, background mode and a spent token are refused; a click token, a click on
Blender's own button, or, for Approve, Angelo's automatic token, are taken. It also requires every
``bpy.ops.angelo.<grant>(...)`` call in the add-on to carry the click, Angelo's own decision, or an ``invoke``.

.. list-table::
   :header-rows: 1

   * - Grants
     - Operators
   * - An outside app's access
     - ``external_app_connect``, ``external_app_copy_setup``, ``external_addon_disable``, ``external_addon_switch``; setting ``allow_local_cli``
   * - AI provider keys, accounts, programs, and where the chat goes
     - ``new_connection``, ``api_key``, ``endpoint_key``, ``personal_endpoint`` (2.2.0: a model server the
       person adds, ``personal_endpoint_ui.add`` and ``set_key``), ``connection_load_key``, ``connection_use``,
       ``use_connection``, ``connection_signin``, ``native_signin``, ``quick_connect``, ``connect_opencode``,
       ``connect_acp_harness``, ``team_sign_in``, ``fab_connection``; settings ``codex_path``, ``claude_path``,
       ``opencode_path``, ``opencode_agent``, ``deepseek_harness_path``, ``qwen_code_path``,
       ``minimax_code_path``, ``kimi_code_path``, ``reuse_codex_login``
   * - Spending
     - ``select_model``, ``custom_model``, ``set_effort``, ``toggle_fast`` (on), ``enhancer_settings``,
       ``ai_render``, ``flow_run``, ``studio_generate``, ``studio_enhance``, ``shot_to_video``,
       ``magnific_finish``; setting
       ``helper_standing_consent``
   * - Trust and approval
     - ``trusted_scripts``, ``set_approval`` (Auto), ``approve`` and ``apply_approved_tool`` (also Angelo's
       automatic decision), ``forget_agent_changes`` (code agent scripts wrote in a folder loads as the person's
       own again; its C door, ``forget_changes``, also refuses any caller outside the person's own grant scope;
       reached from the add-on's preferences, the AI Providers page's Agent permissions and chat bar
       :menuselection:`+ --> Apps and settings --> Forget Agent Changes in a Folder…`, each in the person's own click)
   * - Code from elsewhere
     - ``import_blender_settings`` (add-ons), ``godot_link_install``, ``godot_link`` (on), ``render_engine_setup``
   * - Reading the person's files (2.1.0)
     - ``context_folder`` (Folder as context; its entry ``context_folder_host.attach``)
   * - Listening on the local network (2.2.0)
     - ``face_live`` (Start: a UDP port for a phone's face tracking; its entry ``face_rig_live.start``, which the
       Face Expressions card's Go Live calls)
   * - The person's own vouching (2.2.0)
     - ``face_markers_confirm`` (Markers Look Right: the face's markers are the person's, so the landmark check trusts
       them; its entry ``face_rig_confirm.confirm_markers``, which the Face Expressions card's button calls)
   * - Approved project folders & voice dictation (3.0.0)
     - ``choose_default_project_folder``, ``choose_project_folder`` (``project_folder_ui.set_default_folder`` and
       ``set_project_folder``), ``places_pick_folder`` (``places_store.apply_approved_places``), and ``voice_dictate``
       (``voice.run_dictation_capture``, ``voice_dictation_engines.run_dictation_with_engine``)
   * - Compute server offload, webcam VTuber sandbox & optional component packs (3.1.0–3.3.0)
     - ``server_offload_config`` (``server_offload_ui.configure_compute_server``), ``server_offload_run``
       (``server_offload_ui.start_desktop_offload``), ``server_session_park`` (``server_offload_client.park_session``),
       ``server_session_wake`` (``server_offload_client.wake_session``), ``server_frame_store_clear``
       (``server_offload_client.clear_frame_store``), ``vrm_sandbox_toggle``
       (``face_webcam_mocap.start_webcam_capture``, ``vrm_sandbox.start_vtuber_sandbox``), ``download_component_pack``
       (``component_packs_download.start``, ``install_pack``), and ``remove_component_pack``
       (``component_packs_download.remove``)

2.1.0 grants made from the chat's own cards and pages rather than an operator have their entries guarded the same
way (``grant_guard.entry``; each module's tests run them under ``agent_script``): writing standing rules and letting a
file's rules apply or not (``project_rules.RulesStore.set_global``, ``RulesStore.decide`` in either direction,
``project_rules_host.write_project_text``), and Always run this exact script in this project
(``trusted_scripts.TrustedScripts.remember_script``, ``reviewed_scripts.ReviewedScripts.add``), and the folder
grant itself (``context_folder.Grants.grant``, below ``context_folder_host.attach``). Each of these stores writes its
file before it widens what it holds in memory, so a refused or failed write grants nothing, not even for the session
(re-review r2 S-c); a narrowing change (removing a folder, forgetting a script, clearing or declining rules) applies in
memory first and a failed write is reported, never undone (r3 S-4). Forgetting a script and removing a folder narrow
and are never refused to the person's own controls; agent code changes no rules decision in either direction (G2; the
2.1.0 break-it review, R-1), so declining or clearing rules is refused to it too.

Not grants: opening pages and menus, copying text, the narrowing operators above (those that narrow the person's
accounts, sign-ins or consents are refused to agent code all the same), library items added to the scene, exports,
checks and refreshes, sending feedback, which opens the form in the browser for the person to send, and Continue
after Angelo closes (it asks the agent to go on under the chat's own approval policy, holding until the recovered
scene has been read; it widens nothing).

**Nothing escapes by being missing from a list.** The lists and scanners are ``grant_inventory`` (in the tests
folder). Every Angelo operator is in ``AUDIT``, in ``GROUPED`` (a guarded sibling, as Apply Approved Script is of
Approve) or in ``NOT_A_GRANT`` with a reason, and is judged by what it does: its ``execute``, ``invoke`` and ``modal``
and the functions they call, never its name. A grant widens a permission, trusts or approves anything, stores keys or
sign-ins, spends credits, connects or installs code, sends the person's data out, or writes grant state. Everything
else opens a page or a card, routes the person's own input, narrows, inspects or refreshes, edits the open document,
changes the layout, edits the person's own local data, exports or imports what the person chose, or continues an
approval already given. An operator that reaches a provider, the clipboard, Preferences, another program or files
outside the project has a reason of its own, saying what goes where.

* The operators come from Blender's live registry, in the app (``test_blender_grant_inventory``): every registered
  operator whose class is Angelo's, and every one whose idname names Angelo, C's included. The host test
  (``InventoryTests``) reads the source as a fast check: classes anywhere in a file and in subfolders, subclasses of
  Angelo operators, annotated idnames, ``type()`` classes (one with a computed idname must be named in ``DYNAMIC``),
  and C's ``ot->idname``. Two classes with one idname fail. Pure ``bpy.types.WorkSpaceTool`` toolbar entries (which
  register through ``bpy.utils.register_tool``, never ``bpy.ops``, and inherit no ``Operator`` base or
  ``execute``/``invoke``/``modal``) are excluded by the source scan. Known limits of the toolbar exemption: it applies
  only to ``class`` statements resolving static class definitions, explicit imports, and unambiguous module-level
  aliases—class-attribute imports (such as ``from bpy.types import WorkSpaceTool as Base`` inside a namespace class),
  shadowed or function-local rebound base names, and conditional base definitions with unresolved or cyclic
  alternatives are outside the exemption, and ``type()`` class factories remain subject to the existing inventory
  check.
* C's denied-operator list must hold every guarded operator, a sibling included, and every operator in
  ``ACCOUNT_OPERATORS``: the confinement's operator gate and the refusal to draw a grant button for a script read it.
* An operator outside ``AUDIT`` whose body, or a function one level down, writes the ledger, takes Angelo's automatic
  scope, sets a chat's options or calls a grant entry fails, unless ``REACHES_GRANT_CODE`` says why it is not a grant.
* An operator outside ``AUDIT`` that writes grant state fails, unless ``WRITES_GRANT_STATE`` says it only narrows or
  puts back what the person had granted (restoring a deleted chat with its own options). A writer is a function that
  writes a path built from a ``GRANT_STATE`` name, in its body or kept on ``self`` by its class, and every function
  that calls one. A write through an object whose path arrives as an argument (a chat's session writer) is not
  followed; the chat operators' own reasons judge those.
* Every tool the agent may call only after the person's approval card (``tool_specs``: not read-only) names its
  operator twins in ``APPROVAL_TWINS``, the operators that do the same at the person's click. Each twin is a grant or
  has a reason of its own saying why the card does not apply to it.

A new operator fails these tests until someone has read it and placed it.

Known open items (break-it of the inventory, 2026-11-15): approvals other than scripts' (a pending call's
``authorized``) are Python attributes, not the ledger; a script can call an approval-carded tool's operator twin
without the card, and the confinement refuses that twin's network and private-file effects; and the call-site
check does not follow ``getattr(bpy.ops.angelo, name)``.

Runtime confinement
-------------------

The operator guard closes every path through Angelo's operators. While an agent
script runs, in every review mode, the runtime confinement
(:doc:`script_confinement`) also keeps it from:

* Angelo's private files;
* the grant operators;
* other programs, ``ctypes`` and native code from outside the app;
* taking the guard off.

What a script leaves to run later (a timer, a handler, a thread, a function it
defined) is marked as agent code and runs under the same confinement, so the guard
and the entries refuse it there too. This is no longer an accepted residual risk;
what remains is listed in :doc:`script_confinement`.

**One signal.** The guard and the confinement read the same signal,
``grant_guard.script_running()``, and the entries ``grant_guard.inside_agent_code()``.
Both read the confinement's stack check first (``script_confinement.confined()``),
which a script cannot clear. They are also true while agent code executes in this
process: ``grant_guard.agent_script()`` wraps the one ``exec`` in
``BlenderExecutor``, for every tool that runs a script, in the window, a worker or
a headless session. It is also true while any chat's call of a script-running tool
is marked executing. ``trusted_scripts_ui.agent_script_running`` is the same
signal.

Authority in C
--------------

The Copy setup break-it re-review (2026-11-14) showed that a guard held in
Python can be undone by Python in the same interpreter: tokens, wrappers, caches
and the consent flags themselves. So who may grant is decided in C, in
``_bpy._angelo_guard`` (``bpy_angelo_guard_authority*``), which a script can call
but not change: its module exposes only built-in functions and refuses every
``setattr`` (``test_blender_guard_authority``).

**Click tickets.** Angelo's canvases and card hosts tell the authority where each
control that grants is drawn (``consent_regions``: window, rectangle, the
operator's idname and a digest of its arguments). Only controls are regions: a hit
that takes no press (a reveal's shield, a disabled control, an info row) is never
one, since a press on a control under it would land in two regions, which C refuses
as ambiguous (``test_native_consent_regions``). Registering regions is refused
while an agent script runs; clearing a surface's (an empty list) only narrows and is
taken then too, so a card a script's file load closes leaves nothing armed. The window manager reports
the operating system's pointer moves, presses and focus changes straight to C
(``BPY_angelo_guard_note_input``); no Python call can. A press on an approval's
own control (Approve, Always allow scripts, Allow this file, Accept) mints a ticket
only when it is armed, by the same rule as "A click the person aimed": shown for the
shield (the same control re-laid out while it stays drawn keeps it; one arriving under a
pointer that was not on it starts again), and aimed at by a move into it at any time
since it was drawn (leaving drops it) or by a real move inside it once its shield has
passed, or by the click that brings the window forward, which never grants itself and
arms a press only ``SHIELD_SECONDS`` later. That click is only the press that arrives
with the window's activation (``note_activate``, from ``wm_window``'s activation, within
``ACTIVATION_PRESS_SECONDS`` and before any other event but the activation's own
synthetic move); a window brought forward without a press has none. No other press aims:
presses alone, however far apart, never grant a control that appeared under a resting
pointer. A press on any other granting
control (a picker's model, effort, Fast or approval mode, Media Studio's Generate,
the Flows bar's Run) mints only after a real pointer move inside it at least
``ARM_SECONDS`` (0.3 s) after it was drawn there (the coordinator's ruling on the
review of d3024be): content that re-lays a control under a resting pointer, or under
a moving one, grants nothing on the person's next click, while their hand reaching a
control they read does. "Drawn there" starts again whenever the control's rect or
identity changes, and the 0.3 s count from the first frame that showed it there (its
own window's buffer swap, ``note_presented``; a control placed by an event, a scroll or
a re-flow, takes its own window's next frame, never another window's), never from when
it was made or drawn, so a slow first draw takes none of the person's time. Another
control swapped into a button's slot counts from the frame that shows it, and a
control drawn off screen counts from its first draw in a window. A window losing focus,
or coming forward again, starts every control in it again and drops every aim, as a
consent region does (``note_deactivate``'s and ``note_activate``'s epoch): disarmed and
counted again from the change itself (``epoch_changed``), still on screen where it was, so
the person's move onto it 0.3 s or more after the change arms it, whenever they reach it
and with no redraw to wait for (a control nothing redraws, the pointer resting on it as the
window comes forward, never armed before; build2 on 336a00f, 2026-11-23). A window
still in the back counts its controls from now instead, since nothing in it was seen
since (a press that reaches it, as macOS allows, changes nothing of that), and the press
that brings a window forward restarts them from that press. A control a popup, menu,
search box or tooltip covered is on screen again only from the frame its close draws
(``ui_angelo_note_uncovered``, from ``region_temp_remove``, a popup's resize and its drag):
the window manager's own move after a close never arms it, so a double-click whose first
press closes a menu never grants the control beneath with its second. A control
``block_draw`` doesn't draw (hidden, scrolled away, clipped out of its region, too wide
for its panel) starts again, and counts from the frame that draws it; a control partly
clipped is placed by its whole rect. The guard's consent regions follow the same rule
(``Authority::set_cover``): every temporary region the window draws (``sync_covers``), the
startup cover while it shows, and Angelo's own canvas menus (``GUARD.cover``: the Flows popup,
never over its own rows) are covers; a move over one never aims at a consent region beneath
and a press on one is never its press, and when one goes or moves what it covered starts
again from the next frame. A tooltip counts as a cover and fails closed: a click on a tooltip
over a consent control is refused, though Blender passes the click through to the control.
A temporary region covers only what it draws opaquely (``UI_angelo_temporary_cover``: a
popup's block, a tooltip's box), never its shadow. A tooltip's close never restarts the button
it describes, while that button is where the tooltip opened over it: the person was on it,
reading it (near a window's bottom Blender draws the tooltip over its own button, and the
press that closed it was refused). Every other button its box hid starts again.
A drag's image is no cover (small, offset from the pointer, and the drop ends the drag). A
cover only ever refuses or restarts. A surface's consent regions also take only the moves and
presses Blender's own routing gives the region they are drawn in (``GUARD.consent_regions``'
``region``; the window manager's ``wm_event_pointer_region``, whose area and region steps are
the ones ``wm_event_do_handlers`` takes, so the two never differ): a sidebar (N panel),
toolbar, transparent header, HUD or asset shelf drawn over a card takes the person's input
where it is opaque (its panels, a header's buttons, the shelf's tiles), and the card beneath
sees none of it; where such a region is transparent, Blender gives the input to the card's
region and the card takes it as anywhere. Every overlapping region the window draws is a
restart-only cover: it refuses nothing, and when it hides, shrinks or moves, the consent
regions and Blender's own buttons it covered start again (where it was transparent too: a
restart is the only cost of failing closed). With region overlap off, a sidebar is a region of
its own beside the card's, and the same routing applies. The temporary-region and canvas-menu
covers stay as well: routing already keeps their input from what is beneath, and the covers
restart it when they close. A canvas menu's cover names the region it is drawn in and is set
during an agent's run too; every close clears it (a file load included), and the window's
next draw drops it once its region is gone, as it forgets the consent regions of a surface
whose region is gone (a freed region's address is never reused for them). A restart also
drops a ticket its control's press minted, so a press Blender gave a window-level handler (a
menu taking an outside click) leaves nothing for a later press to take; in the rare case a
cover or a focus change restarts the control between its press and its release, that press is
refused too. A Flows close made on an agent script's (confined) thread is refused by C: the
cover stays, refusing the controls beneath, until the popup opens and closes again or its
region goes. A known limit: on X11
without a compositing manager, a raised window shows nothing until Blender redraws it,
while the restart counts from the activation, so a redraw slower than 0.3 s arms on the
person's first moves after it (Linux is not in 2.1.0);
``window_state`` gives every surface's arming that one record. A press that comes sooner, or with no
move onto the control since, is answered quietly (the coordinator's ruling on the
0.3 s arm, 2026-11-16): C records it with the control (``unarmed``), and the guarded
operator it reaches, a surface's click or Blender's own button, refuses with no
report, toast or "Only your own click"; the control shows "Move onto the button, then
click" for three seconds (``grant_hints``), and a guarded setting's refused change
does the same. The hint resolves the press to a live window's ``session_uid``
before dispatch, then looks up that UID again to draw. A window closed during
dispatch receives no hint. A refusal met by an agent (a script or an agent's tool call,
``agent_tool_scope.agent_acting``) never takes the person's record: it reports as before,
and the person's own press keeps its hint. Any small move inside the control afterwards arms it, a hand's jitter
included, so the next click works without leaving it (``test_blender_fast_press``). A real move has a non-zero delta; simulated events count only in
an app started with ``--enable-event-simulate``. Blender's own grant buttons (menus,
dialogs, Preferences) follow the same rule: each keeps when it was drawn where it is
across redraws while it stays the same control (operator, label, operator values)
in the same place on screen, and a real hover move ``ARM_SECONDS`` later arms it
unless code put the pointer there (``warped_into``). Leaving it, or its moving on
screen (a scrolled sidebar or Preferences, a re-flow), disarms it
(``test_blender_button_arming``). A confirm dialog Blender opens under the pointer
takes the person's click there without a nudge: its confirm runs in the consent the
press that opened it held (``hold_dialog``). Two consequences a person can notice: a
trackpad or pen tap on content that just appeared under a still pointer grants
nothing until the pointer moves; and accessibility tools that warp the pointer onto a
control and click are refused there, as any code that moves the pointer is. The press that brings a window forward never mints one, and two regions under
one press mint nothing. A ticket is single use, bound to its idname and digest, and
lasts five seconds, as a press may be held before its release (``take``, ``grant``).
Keymap items and buttons a script draws never mint one (``test_blender_guard_tickets``).
Code never aims the person's click (the independent review of 9c8b4e57077): wherever
code warps the pointer (``WM_cursor_warp`` reports it, ``note_warp``), the control it
lands in, or one drawn under it later, mints nothing until the person moves out of it
and back in, so their next click, meant for something else, grants nothing there. An
agent script can't warp the pointer, simulate input, or open a menu, panel or popup
under it at all (``Window.cursor_warp`` and ``event_simulate``, ``wm.call_menu`` and
its pie, panel and asset-shelf kin, ``WindowManager.popup_menu`` and the
``invoke_*`` popups: ``test_blender_pointer_warp``). Any popup that opens while an
agent script runs, whatever opened it (a C operator's invoke too), mints nothing for
its buttons, before or after it rebuilds (``PopupBlockHandle::angelo_from_agent``),
and so does one a modal operator the script started opens later. A holding tool (a modal
that takes the window's input ahead of the chat, ``input_policy.HOLDING_TOOLS``) never
commits on a key an agent's opening could send: it commits on the pointer only, is a
grant, commits only what the person drew, or refuses agent code and arms its Return on
the person's own pointer (``test_native_holding_tool_confirms``). An operator an agent
script ran never enters repeat-last or redo (Shift+R, F3, F9), where it would run
again unconfined.

**The keyboard** (the maintainer's ruling, 2026-11-14: "Yes, guarded"). Each surface
reports which of its controls has keyboard focus along with its regions. C takes
that focus as the person's only right after their own real Tab or Shift+Tab, or their
own press on that control; focus that code moves is cleared. An agent script that runs
after that Tab or press voids it, with any focus it gave (the Fusion break-it review,
2026-11-15, N4): the script could change the draw state the surface reports focus from,
so a report after it needs the person's own Tab or press again (``note_agent_run``, when
a script's outermost confined region begins). A real Return, Space or
keypad Enter then mints the focused control's ticket once that control has been on
screen for the arm delay (``ARM_SECONDS`` for a control without a shield, such as a
menu's choice, as a click there needs a move into it that long after it was shown; a
frame not presented yet never counts), or once the arm delay has passed since focus
arrived; never while a temporary region covers it; never for a control not drawn now. The
shortcut by shown time is for focus the person's own Tab, key or press moved, and each Tab
or movement key explains one focus change only; a cursor row an opened popover's rebuild
moved waits the shield from when it arrived or was shown, whichever is later. A Tab counts
only for the surface whose key handler takes it while the window manager dispatches it
(``take_tab``, between ``tab_dispatch`` on and off around a modal's call): the 3D view's
Edit Mode Tab, or one a surface passes on, moves no canvas's focus. A surface reports only focus the
person's own key or press moved: focus a draw handed on because its control went away
(``canvas_focus.follow``) is shown but not reported (``canvas_focus.reported_focus``),
and only the first Return there shows the ring; the next acts, and a grant it reaches
refuses quietly with the hint "Press Tab to reach this button, then Return"
(``grant_hints.answer_at`` takes the Studio window's session number and the
control's rectangle in window pixels). A control's digest binds what it acts on: the
card host's include the card shown (``card_host_input.ident``), the plan chip's its plan. A key sooner (a card that just streamed in, a Tab that scrolled the
control into view) lands on nothing and C records it as the person's unarmed press on
that control, so the surface answers it quietly with the hint "Just shown: press again in
a moment" (``grant_hints.KEY_HINT``), never "Only your own click…". Until 2.2.0 the delay
ran from the Tab alone, so Tab then Return on a control long on screen needed a second
Return. Losing window focus clears it; another surface drawn with nothing
focused does not.

C can drop a focus that a surface still rings: its control scrolled off screen,
an agent's script or tool started, the window lost focus, or the person's popover
closed. Each surface keeps the focus it last reported and where that control is
(``grant_focus.report``). A key on that control asks C again, at the key, whether
it still holds it (``grant_focus.spot``: the same report, which takes nothing a
Tab or press did not give). If C does not, the key acts on nothing, or a grant it
reaches refuses quietly with "Press Tab to reach this button, then Return"; a
text field's Return gets the click hint instead. Never "Only your own click…".
Every surface that reports a focus routes its keys this way
(``grant_hints.key_answer``, ``key_refused`` and ``focus_lost``): the chat, a
modal card, the AI Providers page and its sheets, Media Studio and the Flows
menu, where the menu stays open with the click hint because Tab does nothing
there. A focus C holds, another control, or an agent's call: as before (Claude
reviews of R1's first-key fix, SHOULD-1, and of 05bcc65efe9).

The hint's advice is true with one Tab. When a key is answered with "Press Tab to
reach this button", that control is promised (``grant_focus.promise``): the
person's next Tab on that surface, with its ring still on that control, takes it
back where it is instead of moving on, and the next Tab moves on whatever C then
admits (``canvas_focus.tab_retakes`` / ``take_tab``, asked before the surface takes
the Tab). The promise is spent (and any visible Tab hint for that surface is dismissed at
once) by that Tab, by the surface's next activation key (a new question to C), by
a key or click the surface sees (the chat, Studio, an arrow or press in the ⋯
menu, a non-modifier key or click on a sheet, page, or card), once C holds that
control again (a click, a Tab), when its overlay (sheet, ⋯ menu or card) closes or
is replaced, or when its window closes. A focus C merely dropped (an agent's tool
call, the window left, a slow frame) never holds Tab back, and a field being typed
in has no ring, so its Tab always moves on. The chat, Studio, a card, the AI
Providers page, its sheet and its ⋯ menu all step Tab through it. The ⋯ menu is
the person's popover (``grant_guard.opened`` in their press's scope); its mark
closes the moment the menu closes, also when a sheet replaces it on the same
surface; any sheet that opens closes the menu (an operator's sheet too), and every
page draw tells C the menu is the open popover only while no sheet covers it. Its
Return goes through ``grant_hints.key_answer``; the chat's popovers (the + menu,
the model list, the effort slider) answer a key on a focus C no longer holds with
the click hint (``chat_popovers.by_key``). Known limit (review ag1-0301, inherited from grant-focus): the Approvals,
model and controls popovers have Tab stops (``chat_popovers.tab``), yet a Return on a Tab-focused granting row whose
focus C dropped (switch apps and come back with the ring still drawn) still gets that click hint, not the Tab hint,
and makes no Tab promise: the next Tab moves on to the following row, so press Tab back to the row (or click it).
In Preferences, a sheet's
Return with nothing focused runs the sheet's default through
``grant_hints.answer_at``: the sheet's own checks still speak (an empty key says so
and takes the caret to its field), and a grant the default reaches refuses quietly
while keeping any unsaved key (cleared only once the save finishes, with no save
error alongside the hint) and showing "Press Tab to reach this button, then
Return" on its button; the sheet's next Tab takes that button, so the advice is
true with one Tab. Over the 3D view (``card_host``, opened from the chat's "Use an
API key"), ``ConnectionSheet.grants`` keeps ``submit`` shielded and never runs it
as a default (Claude reviews of 50c4356acce, MUST-1, MUST-2, SHOULD-A, of
72ebe387242, SHOULD-1, NIT-1..3, of bbbb8729d75, NIT-2, NIT-3, and of 0ee8f161297,
MUST-1, MUST-2, SHOULD-1). Known limit (r14, review-mac2-0121): with two
Preferences windows open, a hint or scroll in one can apply to the other; use one
Preferences window while adding a key.

``test_native_grant_focus_surfaces.py`` reads every add-on module's syntax tree, at
any depth. It finds every way to report a focus (``canvas_regions`` given a focus
by keyword, by position or through ``**``; ``grant_focus.report``;
``GUARD.focus``) and fails when the reporting module is not listed. A surface's
key modules are its reporting module plus those listed; every ``key_answer``,
``key_refused`` and ``focus_lost`` call there (through any import alias;
``answer_at`` takes a prebuilt spot and is skipped by this check) must name the
surface and a prefix its report uses, and a surface without Tab must pass
``hint=None``. Names are resolved through
each module's imports and ``getattr`` with a constant; local names shadow module
functions. The acts are found by closure (``grant_focus_flow``): every function, a
module-level lambda included, that reaches ``grant_guard.ticketed`` directly,
through another act or through a name that carries one; a function an act-reaching
decorator wraps; a module-level, class-level or ``self`` name bound to one.
Parameters that carry an act are found by flow, from what the add-on's calls pass
them (a function handed on is taken to be called with the arguments after it, as
``grant_hints.key_answer`` calls it), never by their names; inside a function, a
name bound to one, a container given one and a loop over it carry it too. The
route itself (``grant_hints``) is never an act. In a key module every use of an act
is judged, in its functions and in its module's and classes' own statements: a
call (of an act, a carrying parameter or free variable, a local, a container's
item), a load that hands one on (a dict, ``partial``, a callback argument, a
binding, an attribute named like an act on a receiver the test cannot name), and a
name built at run time on an add-on module (``getattr`` with a computed name,
``vars``, ``__dict__``, ``methodcaller``, ``eval``); an argument of a
``grant_hints`` call or of an act call judged itself, and a load in a test, a
comparison or a loop's iterable, is not a use. A use passes only as a call on the
branch where C still holds the focus on that control as the route's own
``focus_lost`` answer decides (the answer bound once; read from the tree, an early
way out when lost included; same-control matching checks that an argument has the
same value expression with each name in it bound at most once, and checks the
control ID only when both sides are string literals, leaving computed control IDs
outside this static bound), on a branch
every key it admits is a pointer button or Escape (the event's own type; never a
wheel, never under ``not``, ``not in`` or an ``or`` with other keys), or when the
test's ``EXEMPT`` registry counts it with its reason. A comment never counts, a
new use in an exempt function fails, and every evasion the reviews of
72ebe387242 (SHOULD-2) and bbbb8729d75 (SHOULD-1, NIT-1) named has a fixture. The
add-on's modules are read once per process and parsed only when they can refer to
an act (about 140 of 2,000): the test takes about 4 s on the lane VM.

Inside a popover or list the person opened (the coordinator's keyboard ruling,
2026-11-16, so keyboard-only use
keeps what 1.x could do): the surface tells C it opened (``open_surface``, taken only
in the scope of the person's own ticketed press or key; a popover code opens is never
theirs) and reports the control a key acts on as its focus (the effort slider, the
cursor row: ``chat_popovers.key_focus``); while it is open that focus is the person's,
and Return acts on it. An arrow, Home or End mints a ticket only where moving is the
action, a slider (``focus(..., moves=True)``); on a list's row it moves the cursor and
Return picks. Focus the person's own movement key just moved inside their popover grants at once
on a presented unshielded row (Down, Down, Return in Select model), while a shielded row (Revise
plan, Stop planning) still waits ``SHIELD_SECONDS`` from when it was shown on screen and an
unpresented frame never passes; focus that arrives any other way waits the shield from when it
arrived or was shown, whichever is later. Another surface's control with the same digest is a new focus. A field the person pressed
into is focused by them: Return there runs the field's primary action (Media Studio's
Generate, the AI Providers sheet's Save) in that field's ticket; a field code focused
takes none. Closing the popover, or an agent script running, ends it. A keymap item never takes these
tickets: they name the surface's control (``canvas.<action>``, ``card.<action>``,
``page.<action>``), which no operator call takes. Blender's own buttons stay
pointer-only: Blender moves through them with arrow keys, not Tab focus. The one
difference a person can see from before C: a widening change in Blender's Preferences
editor (Always allow scripts, letting other apps reach Angelo, an agent program's
path) now needs a real press on its checkbox or field, where any change made while
the Preferences editor was the active space used to count. Blender 5.3
exposes no accessibility actions (VoiceOver, Narrator), so no screen-reader path
grants either way.

**One physical key gesture.** The window manager gives every keyboard event a press
serial (``wmEvent::press_serial``, Python ``Event.press_serial``;
``WM_angelo_key_gesture.hh``): the press, its auto-repeats and its key-up share it. It is
metadata only (the event's repeat flag, keymaps, queue coalescing and click/drag are
unchanged). It is assigned in ``wm_event_add_ghostevent`` (and for simulated events)
before any handler can take the event, across every window, keyed by the physical source:
the platform's number for the physical key where GHOST has it (``physical_key``: X11 keycode;
Wayland's XKB key code, evdev code + 8, with its 6-bit allocated seat id, never reused while held
until 64 seat allocations wrap the counter; Win32 make code with its E0 and E1
prefixes, a key without a scan code keeping GHOST's key; Cocoa key code), so a layout change
during a hold names the same gesture; else GHOST's own key, before the window manager maps it
and before numpad emulation (left and right Super, main and keypad Enter, an NDOF Enter and the
keyboard's Return are separate gestures). A press the platform does not flag as a repeat (nor as the continuation of one
press: an input method's later characters, ``GHOST_TEventKeyData::is_continuation``) starts a
new serial even while a hold of that key is remembered; a flagged one continues the hold, or
starts a serial marked held when none is remembered. A gesture never spans a keyboard focus
boundary: on X11 and Wayland every keyboard focus change of a window, on Win32 and Cocoa an
application activation (switching Blender's own windows is seen whole there). GHOST marks a key
already down at the boundary inherited (``is_inherited``) at its first event since, and sets the
repeat flag on such a press; the window manager keeps the repeat flag it receives and assigns the
serials: an inherited press
starts a new serial marked held, replacing any hold remembered from before (its own press went
elsewhere, or the key may have gone up and down elsewhere since), and an inherited key-up has
serial 0, so nothing armed before the boundary can match it. An event that only repairs a window's
modifier state (``is_state_repair``: the window manager's activation and deactivation sync,
Wayland's keyboard enter, X11's focus workaround, Cocoa's activation sync) touches no gesture and
has serial 0. So no focus change has to clear anything (another window's hold is never erased)
and no timer decides that a key went up. Per backend: X11 marks the keys down in the KeymapNotify
the server sends after every FocusIn (a pointer crossing's only forgets released keys), never a
round trip; it folds a core auto-repeat's KeyRelease/KeyPress pair (no detectable auto-repeat, as
the server negotiated it) into one repeat before the input method sees it, and an event the input
method takes leaves no repeat marker and ends a key's inheritance at its release. Wayland marks
every key of a keyboard enter; the press it sends for a held repeating key, and that key's
repeat, wait for the enter's modifiers event, so the key is named under the layout group the
enter brings and no repeat runs before. A surface that goes stops its key repeat,
and no repeat starts without a keyboard surface. Win32 keeps its own down set by physical
source (main and keypad Enter apart, though both are ``VK_RETURN``) and, at application
activation (``WM_ACTIVATEAPP``; switching Blender's windows sends none), takes the keys down then
as inherited by physical source (each down virtual key's scan code under the active layout — plus
an approximate E0 twin only for virtual keys two physical keys share, ``VK_RETURN`` and the
keypad-shared navigation/editing keys, matched on both scan code and virtual key so Num Lock keeps
keypad digits distinct, with exact entries taking precedence — as well as the down virtual key
itself so scanless ``MakeCode == 0`` packets match even when the layout maps a scan code, and
unmapped keyboard virtual keys also match scanned hardware packets): each source until Blender delivers an event of
it (a repeat filter or an input method that takes the event leaves it inherited), and until its
virtual key is up with no raw input still queued (checked at its break and whenever the message
queue drains). Cocoa reads which physical keys
are down when the application becomes active (``CGEventSourceKeyState``, by key code) and which
modifiers (the activating event's ``modifierFlags``, the source of its repair); a modifier key's
own flags event ends its family's inheritance once the family's flag is up, even when the
aggregate flags did not change. An NDOF
key's release goes to the window that got its press, wherever the pointer is, unless a window was
activated or deactivated since the press or that window closed: then it goes nowhere and the
device's next press of the key is a new gesture. Known limits: an X11 core repeat pair whose press
is not yet read when its release is (split across reads) is not folded, so its release ends the
hold, and a release and re-press within one server millisecond read as a repeat (Blender's own
timestamp guard drops such a press); Windows keeps one state per virtual key, so with one of two
keys sharing a virtual key held at activation, a fresh press of the other is taken as held (it
acts on nothing; pressed again, it does), a gap no Windows API closes without reading every
keystroke typed into other applications; a key pressed in the instant between an activation and
its snapshot is taken as inherited; an input method that withdraws an already queued key-down
(``WM_IME_ENDCOMPOSITION``) after Blender marked the source delivered leaves it not inherited; on
Win32, a scanless break (``MakeCode == 0``) can recover a scanned make only when it can identify
that make by its GHOST key (a layout switch that changes the key's GHOST name between a scanned
make and a scanless break leaves the scanned make tracked); on
Wayland, whose keyboard leave can be read by its input thread between the main thread's window
pass and its NDOF poll, an NDOF key released in that interval still reaches the window it left,
a key edge the input thread queues (including an inherited enter press that consumes its marker)
can reach the window manager after a release the main thread dispatched directly, and the 6-bit
allocated seat id wraps after 64 seat allocations (so a new seat can then share a surviving seat's
id and hold). A surface that arms a control on a press fires it only
on a key-up with the same serial, and takes a press as the key's own only when its serial is
new and the platform does not flag it as a repeat. Cost: a hash-map lookup per keyboard
event (``wm_angelo_key_gesture_test`` prints the measured figure).

**Scopes.** A ticket opens the person's scope, in which any guarded operator may
run. Angelo's own automatic decision (Auto, a headless session, a worker's approval
route) opens an automatic scope, in which only the operators C lists for it run:
Approve and Apply approved step, as before C (``allow_automatic``, add-only). A test
harness's scope (``stand_in``, ``harness``) exists only in an app started with
``--enable-event-simulate``. A setting widens only in the person's scope or with its
own checkbox's ticket. A dialog an operator opens for the person keeps their consent
for its confirm, for that operator instance only (``carry``, ``hold_dialog``): three
minutes, a slow reader's confirm (``DIALOG_SECONDS``; a file browser's pick five,
``BROWSE_SECONDS``, for an operator that declares ``grant_browse``), and never across
an agent change: an agent script's run, any agent tool that is not read-only, or an
agent's native job (``grant_gestures.agent_changed``, which ``BlenderExecutor`` notes
before each), and work that lands from outside the person's present input, noted where
a result applies, never for progress or a status (``grant_gestures.landed``): a job
manager job's end (``JobManager._end``, on the main thread), a generation's files
(``StudioJobs.pump``, for Media Studio, flows and the chat), a flow step that finished
(``flow_runner.advance``), a Media Studio fit or check, a placed photo drop, a Library or
Fab import, and an engine's request over its link (``engine_link._handle``). It ends
dialogs' held consent and gestures' holds only (C's ``outside_work``): the person's own
presses, moves and focus stay theirs, since outside work synthesizes no input, so a
generation running for minutes never keeps them from granting. An agent's own run or
tool resets those too (``agent_changed``). Every ``bpy.app.timers.register`` site and
every main-thread drain of a worker queue is classified as landing at named apply-sites
or as landing nothing, with its reason (``landing_classification``), and each landing
site notes once per result and never per progress tick (``test_native_landing``); work
outside that list is bound only by what the operators' ``consent_target`` reads. An
external AI app's call is an agent tool: it runs through the
chat's tool pump and ``BlenderExecutor``. After any of these the dialog needs the
person's fresh press. Streamed chat text is not a change and ends nothing. Whether a
tool writes is read from ``tool_specs.READ_ONLY_TOOLS``, a frozenset taken as the tools
register. A spec's annotations are descriptive only: they are a dict, which ``dict``'s
own methods can still change, so no decision reads ``readOnlyHint`` outside that
registration (an AST test pins it), and the call check reads the tools' schemas from
``tool_specs.SCHEMAS``, a read-only copy taken then, and every family's validator reads
its own read-only copies (``read_only``: each ``*_spec.py`` seals the tables its checks
read once its tools are built, and a validator that builds values from a schema works on
a plain copy of the registered one per call); an unknown tool counts as a scene
mutation. While a confined script runs, other threads read whatever module attribute it
rebinds (``READ_ONLY_TOOLS``, a ``sys.modules`` entry) until its region ends and the
journal puts it back; that grants nothing. What a
confirm acts on is bound as its dialog opens and must be the same at the confirm, for
every guarded operator (``grant_gestures.dialog_target``): the document and scene
Angelo's window shows, the dialog window's scene, the chat (its id, document and
connection), and its subject in Blender: the active object, the selected objects and
the node tree its editor shows (a flow), so a read-only tool that changes any of them
leaves the confirm nothing to grant. Every guarded operator that opens a dialog or a
file browser declares ``consent_target``: what else its execute reads (a flow's selected
nodes, the chat's model, a Media Studio area's run), or None when it reads nothing more;
it adds to those fields and never replaces them, and a target that can no longer be read
is absent at both ends. The dialog's own
properties are not bound: only its own drawing reaches them, the person's edits
(``test_native_dialog_consent``; ``test_blender_pointer_warp`` leaves the trust dialog
open across an agent script and across an agent's typed tool). An operator an agent script runs
never stores the last-used properties of the person's next invoke, and never enters
repeat-last or redo: F9 "Adjust Last Operation" no longer offers the agent's last
operator.

The chat canvas registers its granting controls as ``canvas.<action>`` with the
digest of the control's value (``grant_guard.canvas_regions``), and runs the click's
dispatch in that ticket's grant scope (``grant_guard.by_click``). Every surface of
Angelo's own that reaches a grant does the same with its own prefix: the cards
(``card.``), the AI Providers page and its sheet (``page.``, ``sheet.``), the
Library (``library.``), Media Studio (``studio.``: Generate, Enhance, a workflow's
run, check and fit) and the Generation Flows bar (``flow.``: Run), through
``grant_guard.ticketed``. A key runs in the ticket of the control the person
focused, so C decides whether it counts. A gesture that reaches its grant after
its press keeps that press's consent in C (``grant_gestures``): ``deferred`` for a
step that runs once a card has closed (the engine suggestion's folder picker), and
``press_hold`` / ``dragged`` for a drag (the effort slider), spent once per move.
A drag's hold lives seconds (``hold_gesture``), ends with its release
(``final=True``), lasts only while the person's button is down (the first move with
no button down ends it, release seen or not), and goes when any window loses focus
or an agent script runs, so nothing of a gesture outlives it
(``test_native_grant_gestures``, ``AGestureHoldEndsWithThePersonsButton``).
A surface that called a grant operator outside such a scope refused the person's
own click as it refuses a script's; in 2.0.0 Media Studio and the Flows bar did,
until they registered their controls. ``test_native_grant_call_sites``
(``grant_call_sites``) keeps every call of a grant operator in the shipped add-on
reached only through such a scope, a guarded operator's own body or a declared
reason. It matches openers by their exact owner and name, and Angelo's own automatic
scope covers a call only at a site listed in ``AUTOMATIC`` with why no press is
needed there, so a UI surface can't pass for covered by it.

GUI suites click a grant control as the person does: through the window
(``qa_input.press``, ``window_click``, ``aim``; ``popup_button`` and
``region_button`` find Blender's own buttons where they are drawn), so C mints the
press's ticket. Each keeps a check that the same grant from a script is refused.
A suite that tests a form rather than its click may stand in for the person
through the harness scope; ``test_blender_harness_confined`` pins that an agent
script never enters that scope where it exists, ``test_blender_guard_authority``
that a shipped app has none, and ``test_blender_grant_surfaces`` keeps each such
surface's real path (Auto, a script's Review, a connection's key) covered by real
presses.

**The ledger.** The grant state lives in C: trusted scripts per chat, Always
allow scripts, approved scripts, external clients' allowed script files, the
scripts the person chose to Always run in a project (``reviewed_scripts``), each
chat's Folder as context (``context_folders``), and the standing rules' decisions
and All projects text by digest (``rule_decisions``, ``global_rules``; all 2.1.0),
and the rest as it moves there. Each namespace narrows to one value; any other value is
set only inside a grant scope, opened by a taken ticket (``grant``) or Angelo's
own automatic decision (``automatic``), on that thread. Agent code writes nothing
there in either direction: ``set`` and ``remove`` refuse it, narrowing included
(the Fusion audit's G2), while the person's controls and Angelo's own code still
narrow. Values are exactly None, bool, int, float
or str.

**Admission.** ``run_confined`` digests a script's text in C and runs it only
when the ledger holds that exact text approved for that call, and only once
(``BPY_angelo_guard_authority_admits``). The approval is written by the person's
Approve, or by Angelo when a standing consent held in the ledger (the chat
trusted, Always allow scripts, the external app's allowed file) covers the
script; a standing consent alone admits nothing, so a script one must not cover
(it touches preferences or Angelo itself) still asks. Auto alone admits no Python:
in Auto, a script runs on the person's Approve, or on a standing consent the
person gave that covers it.

**Which state is grant state.** The inventory finds every name a state file can be
written under by where Angelo reads or writes files, not by how a name looks: every
path argument of a filesystem call (``x / y``, ``os.path.join``, ``Path``,
``with_name``, ``open``, ``os``'s and ``shutil``'s file calls, Blender's
``user_resource``/``resource_path`` with ``path=``, ``tempfile``'s ``prefix``,
``suffix`` and ``dir``, and ``private_roots``' ``allocate`` and ``declare``), its
literals and the literal parts of its f-strings, concatenations and templates, and
every module-level constant it names, followed through imports and tuples. Every
module-level string named like a path (``FILE``, ``NAME``, ``FOLDER``, ``PREFIX``, ``DIR``,
``PATH``) or shaped like a file name is judged too. Each is in ``GRANT_STATE`` (it
holds or decides a grant: who may act or connect, standing approval and each chat's
approval policy, sign-ins and keys, trust, what is private, policy, restricting
records, which code runs, what a spend runs with), ``NOT_GRANT_STATE`` (the person's
own work, interface state, Angelo's records and scratch files) or ``NOT_STATE`` (not
a file, a bare suffix, an output name, something shipped read-only, another
program's files), with a reason. Grant state is held in the ledger or a guarded
private root; a new name fails the test until someone has judged it.

The core is plain C++ (``bpy_angelo_guard_authority_core``), with GTests that
also build on their own (``tests/angelo_guard/build_core_tests.sh``).

Residuals (2.0.0)
-----------------

The boundary is **agent code**: code the confinement marks as the agent's, by its
frames or by the confined run it belongs to. What the Fusion audit (2026-11-15)
found on that boundary, and where each stands:

* **The ledger (G2), closed.** Agent code cannot write the ledger in either
  direction, so a script can neither give nor withdraw an approval, a mode or a
  trust, its own chat's or another's.
* **The function behind a grant (G3), closed.** An entry carries no
  ``__wrapped__``; agent code cannot read an installed function's closure (the
  confinement refuses it, by attribute, ``attrgetter`` or ``inspect`` alike); and,
  in depth, the function an entry guards is sealed in C (``_angelo_guard.seal``):
  what it holds can be called only from the entry's own code, which judges the call
  first. The same seal holds each grant operator's ``execute`` and ``invoke``.
* **Unconfined code in Angelo's process (G7), accepted.** Python that is not agent
  code, Angelo's own or an installed add-on's, runs with Blender's full privileges:
  it can call ``automatic`` and every entry, as it could reimplement them. The grant
  operators themselves still take effect only from the person's own click (a press
  ticket an add-on cannot mint), and ``NOT_YOURS`` says what the guard refuses: an
  agent script or a keymap entry. The fix is a separate helper process that holds
  keys, the ledger and the consent surface (the helper-process design,
  2026-11-15), planned for 2.1 or 2.2.
* **What a mirror reads (2.1.0 review round 2, N-1), accepted at parity.** Every
  mirrored namespace (Always allow, each chat's mode, the rules' decisions and All
  projects text, remembered scripts, context folders) is filled by Angelo's own
  code, in its automatic scope, from a file at a path Python holds. The
  confinement hides Angelo's modules from agent code, so no agent route to that
  path is known: this is the G7 class. The fix for the class: mirror only from a
  file C confirms is inside Angelo's guarded private root, or have the helper
  process own the files.
