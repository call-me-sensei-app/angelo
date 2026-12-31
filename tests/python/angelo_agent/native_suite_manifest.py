# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Explicit classification of every native Blender suite for run_native_suites.py.

Each ``test_blender_*.py`` file appears exactly once (enforced by
test_native_suite_runner.py). The class, flags and report contract below were
read from each suite's own guards, docstring and receipt code, not inferred
from its name. Update this file whenever a native suite is added, renamed or
changes how it signals success.

Classes:

* ``BACKGROUND``: runs with ``--background``; no window, provider or account.
* ``GUI``: needs a real window (timers, screenshots, synthetic events); never
  uses a provider, account or paid request.
* ``LIVE``: real provider access (paid subscription turns or network probes of
  provider endpoints) or the caller's real login Keychain (throwaway
  test-only items). Runs only with ``--allow-live`` plus an exact
  ``--include`` of its name, and only when the caller has exported the suite's
  own opt-in variables.

A suite runs on every platform unless ``platforms`` names the ``sys.platform``
values its code depends on; the runner skips it elsewhere with
``platform_reason``. ``EXCLUDED`` lists other native entry points the runner
never launches and ``HELPERS`` the imported modules (``native_suite_other_files``).
"""

from dataclasses import dataclass, replace
from typing import Optional, Tuple

from native_suite_other_files import EXCLUDED, HELPERS  # noqa: F401  (part of this manifest)

BACKGROUND, GUI, LIVE = "BACKGROUND", "GUI", "LIVE"
# A LIVE suite that bills a real provider declares this opt-in: the caller's account-2 profile
# (provider_isolation.OPT_IN; run_native_suites pins the suite's runtime profile to it).
REAL_PROVIDERS = "ANGELO_TEST_REAL_PROVIDERS"
CLASSES = (BACKGROUND, GUI, LIVE)
DEFAULT_TIMEOUT = 300
# The longest one load of Cycles' render kernels may take in a production job suite (production_jobs_harness): a
# cold Metal compile on a new Cycles version took longer than a phase (1.1 render_deadline). Such loads count against
# neither the suite's phases nor its timeout, and the runner extends its kill timeout by this much.
KERNEL_LOAD_CAP_S = 900
# The options naming a game-engine editor a suite starts. Every Angelo on the machine detects a running editor through
# the process table (engine_detect) and shows its one-time suggestion card, so such a suite runs alone (serial): run
# beside test_blender_chat_start_states, a headless Godot put "Godot is open" over its window (1.0.8 re-cut).
ENGINE_EDITOR_OPTIONS = ("ANGELO_QA_GODOT",)
# ``output_root`` resolved by the runner at run time to native_suite_paths.short_temp_root():
# /private/tmp on macOS (104-byte socket paths), the temp folder elsewhere.
SHORT_TEMP_ROOT = "<short temp root>"
# Reasons shared by suites that cannot run on every platform.
POSIX_STAND_IN_CLIS = ("The stand-in claude/codex CLIs are POSIX shell wrappers (fake_provider_cli.install); "
                       "Windows needs .cmd or .exe stand-ins.")


@dataclass(frozen=True)
class Report:
    """A JSON receipt the suite writes; checked after exit (fail closed)."""

    path: str                        # relative to the suite's ANGELO_QA_DIR
    success_key: Optional[str] = "success"   # field that must be exactly true; None: checks only
    require_complete_phase: bool = False      # GUI receipts that also record phase == "complete"
    env: Optional[str] = None        # variable the suite reads for its report path, set by the runner
    expected_fields: Tuple[Tuple[str, str], ...] = ()  # identity fields in the JSON object
    required_checks: Tuple[str, ...] = ()        # keys that must appear in the checks mapping
    opt_in_checks: Optional[Tuple[str, Tuple[str, ...]]] = None  # extra checks when the child option is "1"
    one_file_fault_hooks: Tuple[str, ...] = ()  # typed hook evidence for the same opt-in


@dataclass(frozen=True)
class TimingHeadroom:
    """Measured headroom for a timing-bound BACKGROUND suite kept parallel under ``--jobs N``.

    Enforced by ``test_native_suite_exclusive_timing.py``: every timing-bound BACKGROUND suite declares either
    ``serial=True`` (when ``concurrent > 0.7 * budget``) or a ``TimingHeadroom`` whose positive
    ``(budget, alone, concurrent)`` satisfies ``budget / concurrent >= 1 / 0.7`` against the suite's real budget
    (measured on the asserted metric, in ``unit``: ``"s"``, ``"ms"``, or ``"ratio"``).
    """

    budget: float
    alone: float
    concurrent: float
    metric: str = ""
    unit: str = "s"


@dataclass(frozen=True)
class Variant:
    """One declared way to run a suite: ``env`` (name, value) pairs the runner sets for that run, over the caller's."""

    name: str
    env: Tuple[Tuple[str, str], ...]
    purpose: str = ""
    window: Optional[Tuple[int, int]] = None   # A GUI run's window (width, height), with the shared window flags
    language: str = ""   # The locale its pictures must be drawn in, when no env value names one (qa_capture_looks)


# The + menu's fold drawn at the windows of the common laptop screens (less the macOS menu bar): each run starts
# Blender at that size and fails if the window is not that size (test_blender_plus_menu_fold, 1.0.8).
PLUS_MENU_WINDOWS = tuple(
    Variant("w%d" % w, (("ANGELO_PLUS_MENU_WINDOW", "%dx%d" % (w, h)),), "A %d x %d window" % (w, h), (w, h))
    for w, h in ((1440, 875), (1280, 775), (1024, 700)))
# The fold drawn at larger Resolution Scales: inside the promise (1.25 at 1024 x 700: nothing scrolls) and beyond it
# (2 and 4: the list scrolls with its fold cue, a whole row of tiles in view, nothing cut, every feature reachable), in
# English, German and Arabic, at 1024 x 700, 1280 x 775 and the window Angelo opens by default (2.2.0: at 4 the
# popup was a sliver over its footer, so no feature could be reached from the chat bar).
PLUS_MENU_SCALED = PLUS_MENU_WINDOWS + (Variant("default", (), "The window Angelo opens by default"),) + tuple(
    Variant("w%ds%s" % (w, str(scale).replace(".", "")), (("ANGELO_PLUS_MENU_WINDOW", "%dx%d" % (w, h)),
                                                         ("ANGELO_PLUS_MENU_SCALE", str(scale))),
            "A %d x %d window at Resolution Scale %s" % (w, h, scale), (w, h))
    for (w, h), scales in (((1024, 700), (1.25, 2, 4)), ((1280, 775), (2, 4))) for scale in scales) + tuple(
    Variant("s%s" % scale, (("ANGELO_PLUS_MENU_SCALE", str(scale)),),
            "The default window at Resolution Scale %s" % scale)
    for scale in (2, 4))

# Design A′'s rollout switch (``worker_chat_seams.enabled``): every worker-chat suite runs both ways, never pinned to
# one, so neither path loses coverage while the switch exists (doc/angelo/parallel_agents.rst).
WORKER_CHAT_HOST = (
    Variant("hosted", (("ANGELO_WORKER_CHAT_HOST", "1"),),
            "A worker chat's Controller and provider run in its worker; Angelo keeps a mirror (the default)"),
    Variant("lanes", (("ANGELO_WORKER_CHAT_HOST", "0"),),
            "The rollout fallback: the chat's Controller in Angelo, its edits on lanes to the worker"),
)


@dataclass(frozen=True)
class Suite:
    script: str
    kind: str
    purpose: str
    report: Optional[Report] = None
    marker: Optional[str] = None     # stdout completion line, for suites without a JSON receipt
    window: Optional[bool] = None    # LIVE only: whether the suite needs a window
    event_simulate: bool = False     # suite asserts or calls Window.event_simulate
    harness: Optional[bool] = None   # True: stands in for the person through C's harness scope, so it runs with
                                     # --enable-event-simulate, BACKGROUND included; False: proves the harness is
                                     # refused without it; None: never uses it (native_suite_harness checks)
    real_input: bool = False         # needs the machine's own keyboard, mouse or clipboard, or Blender's idle sleep:
                                     # its window runs without the runner's input isolation (--enable-event-simulate)
    default_chat: bool = False       # needs Angelo's default chat startup (no ANGELO_DISABLE_DEFAULT_CHAT)
    first_launch: bool = False       # needs Angelo's startup cards and welcome (no ANGELO_DISABLE_INTRO): the suite
                                     # sees the real first frames, Blender's startup splash included
    gui_superset: bool = False       # BACKGROUND suite that adds window-only checks when --gui is given
    host_args: Tuple[str, ...] = ()  # non-empty: start with host Python and these arguments
                                     # ({binary}, {qa} are substituted); the suite launches the binary
    output_root: Optional[str] = None  # the suite refuses QA directories outside this root (SHORT_TEMP_ROOT:
                                       # resolved for the running platform)
    serial: bool = False             # documented to run alone, never beside other suites; includes every suite that
                                     # starts a game-engine editor (ENGINE_EDITOR_OPTIONS: every Angelo detects it)
                                     # and every timing-bound BACKGROUND suite whose --jobs 8 concurrent max exceeds
                                     # 0.7 * budget (enforced by test_native_suite_exclusive_timing.py)
    timing_headroom: Optional[TimingHeadroom] = None  # recorded (budget, alone, concurrent) for timing-bound
                                                      # BACKGROUND suites kept parallel (budget / concurrent >= 1/0.7)
    state_in_qa: bool = False        # the suite requires its state, accounts and Blender user
                                     # resources inside ANGELO_QA_DIR, so the runner nests them there
    extra_args: Tuple[str, ...] = ()  # additional Blender arguments before --python
    # The preference drives auto-execution, so no --disable-autoexec: a command line override holds for the whole
    # session. Factory preferences start it off.
    autoexec_preference: bool = False
    timeout: int = DEFAULT_TIMEOUT
    kernel_load_cap: int = 0         # seconds of Cycles kernel loading its harness discounts (KERNEL_LOAD_CAPPED);
                                     # the runner adds them to the kill timeout
    live_env: Tuple[str, ...] = ()   # opt-in variables a LIVE suite reads from the caller
    options_env: Tuple[str, ...] = ()  # non-secret options any suite may take from the caller (languages ...)
    inputs: Tuple[str, ...] = ()     # machine inputs (native_suite_inputs.RESOLVERS): resolved by the runner into
                                     # their option variable, or the suite is skipped with the reason; "lfs:<folder>":
                                     # Git LFS files the suite reads, a pointer among them fails it (native_suite_inputs)
    platforms: Tuple[str, ...] = ()  # sys.platform values the suite's code can run on; empty: every platform
    platform_reason: str = ""        # why it cannot run elsewhere (the runner's skip reason)
    variants: Tuple[Variant, ...] = ()  # each a separate run (``expand``), named ``<suite>@<variant>``
    variant: Optional[Variant] = None   # set on an expanded run only
    needs_opengl: bool = False       # needs a working OpenGL driver; skipped (never passed) where the runner is told
                                     # the machine has none (ANGELO_QA_NO_OPENGL), counted from a GPU machine's run
    notes: str = ""

    @property
    def name(self):
        return self.script[:-3] + ("@" + self.variant.name if self.variant is not None else "")

    @property
    def needs_window(self):
        return self.window if self.kind == LIVE else self.kind == GUI

    @property
    def host_launcher(self):
        return bool(self.host_args)

    def runs_on(self, platform):
        return not self.platforms or platform in self.platforms


def expand(suites):
    """The runs ``suites`` declare: one per variant for a suite that declares variants, else the suite itself."""
    runs = []
    for suite in suites:
        runs += [replace(suite, variants=(), variant=variant) for variant in suite.variants] or [suite]
    return tuple(runs)


INSTALLED_HOST = ("Imports the app's installed host modules (bpy.utils.system_resource), so it "
                  "validates the binary's bundled add-on, not this checkout's Python.")

WINDOWS_ATTACHMENT_FAULT_OPTION = "ANGELO_QA_REQUIRE_ONE_FILE_ENCODE_FAILURE"
WINDOWS_ATTACHMENT_FAULT_HOOKS = (
    "_test_fail_next_one_file_after",
    "_test_fail_next_one_file_publication",
    "_test_fail_next_one_file_rollback_delivery",
    "_test_fail_next_one_file_rollback_decode",
    "_test_one_file_rollback_preview_cancellations",
)
WINDOWS_ATTACHMENT_CHECKS = (
    "windows_full_feature_importers_available",
    "windows_attachment_has_no_connected_provider",
    "windows_attachment_never_starts_provider",
    "team_ordinary_redo_is_available",
    "team_ordinary_redo_has_expected_step",
    "team_ask_names_the_item",
    "team_ask_pending_stop",
    "team_stop_cancels_pending_download",
    "team_visible_stop_precedes_handoff",
    "team_unchanged_history_stop",
    "team_ask_pending_start_first",
    "team_cancel_in_ready_gap_keeps_the_payload",
    "team_write_claim_start_first",
    "team_visible_stop_follows_native_write",
    "team_visible_late_stop_leaves_job_for_settlement",
    "team_visible_late_stop_preserves_native_result",
    "team_visible_late_stop_persists_native_result",
    "team_ask_pending_cleanup_retry",
    "team_windows_owned_folder_matches_open_handle",
    "team_windows_cleanup_queued_after_job_retired",
    "team_windows_rmdir_reports_sharing_violation",
    "team_windows_folder_identity_survives_refusal",
    "team_windows_cleanup_timer_retires_exact_folder",
    "team_native_success_cleanup_retry",
    "team_packed_image_cleanup_retry",
    "team_one_undo_removes_cleanup_retry",
    "team_native_success_start_first",
    "team_packed_image_start_first",
    "team_one_undo_removes_start_first",
    "team_earlier_success_survives_late_stopped_download",
    "folder_windows_descriptor_matches_admitted_copy",
    "folder_windows_delivery_is_held_before_write",
    "folder_windows_unlink_reports_sharing_violation",
    "folder_windows_copy_identity_survives_refusal",
    "folder_windows_cleanup_queued_after_job_retired",
    "folder_windows_cleanup_timer_retires_exact_copy",
    "folder_windows_import_is_packed_after_cleanup",
    "folder_windows_one_undo_removes_import",
    "folder_windows_one_redo_restores_import",
)
TEAM_ROLLBACK_DECODE_CASES = ("rollback_before_main", "rollback_after_main", "rollback_throw")
WINDOWS_ATTACHMENT_FAULT_CHECKS = (
    "team_ask_pending_rollback",
    "team_unchanged_history_rollback",
    "team_rollback_preserves_dirty_predecessor",
    "team_ordinary_redo_restores_collection_member",
    "team_failed_rollback_witnesses_installed_before",
) + tuple(
    prefix + case
    for case in ("publication_refused", "after_publication", "rollback_delivery", *TEAM_ROLLBACK_DECODE_CASES)
    for prefix in ("team_terminal_receipt_", "team_request_checkpoint_restores_scene_",
                   "team_settled_recovery_retires_action_")
) + tuple("team_failed_rollback_main_" + case for case in TEAM_ROLLBACK_DECODE_CASES) + tuple(
    "team_rollback_cancels_preview_before_handoff_" + case
    for case in ("rollback_delivery", *TEAM_ROLLBACK_DECODE_CASES)
)
from native_suite_manifest_motion import MOTION_SUITES  # noqa: E402  (after Suite, Report and the rest)

SUITES = (
    Suite("test_blender_bake_auto_smooth.py", BACKGROUND,
          "Bake Auto Smooth: exact shading on held-out meshes, one evaluated mesh for every user (unselected and "
          "hidden too), each refusal changes nothing, one Undo step, Apply names it; 10,000 shared users timed",
          Report("results.json"), timeout=600),
    Suite("test_blender_commit_settle.py", BACKGROUND,
          "A commit's proofs follow its last callback-capable evaluation: settle shortcut, stale handler, late callback",
          Report("results.json", "completed")),
    Suite("test_blender_stock_asset_brush_dependencies.py", BACKGROUND,
          "Load-only Brush: shared dependencies, Undo/Redo, branch pruning and rollback",
          Report("stock-asset-brush-dependencies.json", require_complete_phase=True),
          timeout=300, serial=True),

    Suite("test_blender_stock_asset_recovery_gui.py", GUI,
          "Actual context refusal, retained owner and explicit Asset Recovery sidebar action",
          Report("stock-asset-recovery-gui.json", require_complete_phase=True),
          timeout=240, serial=True),

    Suite("test_blender_window_tooltip_background.py", BACKGROUND,
          "The window's own tooltip in background mode refuses draw-owned operations and native resize, "
          "and can read the global tooltip font style",
          Report("window-tooltip-background.json"), timeout=120, event_simulate=True,
          notes="The review of 6254b053a1c, MUST-1. No provider, account or network."),
    Suite("test_blender_window_tooltip_gui.py", GUI,
          "Native canvas tooltips at both window edges, Arabic glyphs, stationary renewal, font reload and "
          "withdrawal, live resize, draw-owned DPI metrics, native motion across activation, stock button and "
          "3D gizmo handoffs, and separate window invalidation and requester teardown",
          Report("window-tooltip-gui.json", require_complete_phase=True), event_simulate=True,
          timeout=240, serial=True,
          notes="Real draw callbacks, window input and screenshots. No provider, account or network."),
    Suite("test_blender_waiting_tooltips_gui.py", GUI,
          "The waiting chat keeps reusing timer frames during canvas hover and renews the native tooltip during reuse "
          "in a narrow chat. Checks font changes on reused frames, the painted RTL row's anchor, and bounded full "
          "draws during paired idle and hovered cost samples without starting a provider",
          Report("waiting-tooltips-gui.json", require_complete_phase=True), event_simulate=True,
          default_chat=True, timeout=120, serial=True),
    Suite("test_blender_stock_asset_undo.py", BACKGROUND,
          "Seven blend asset modes and GLB: dirty Before, one Undo/Redo, restore and save/reopen",
          Report("stock-asset-undo.json", require_complete_phase=True), timeout=600, serial=True),

    Suite("test_blender_report_untranslated.py", BACKGROUND,
          "Report.message_untranslated in a Japanese interface: a plain report's message ID, a %s report's message ID "
          "filled in English, empty for text translated before the report call and when nothing was translated. "
          "A camera override report exercises numbered integer and string arguments in Arabic",
          Report("report-untranslated.json"), timeout=120,
          notes="Saves and reopens one small .blend in its QA folder; a Python render engine raises translated and English errors."),

    Suite("test_blender_external_visibility.py", BACKGROUND,
          "MCP visibility readers on real bpy: every window-state section, Edit Mode counts, scene cameras and orbits "
          "as free cameras that angelo_view accepts", marker="EXTERNAL VISIBILITY ON BPY: OK", timeout=120),

    Suite("test_blender_external_state.py", BACKGROUND,
          "angelo_state's tool section on real RNA in every context mode of the workspace-tool enum (an object of "
          "each kind in each mode): Blender's own context mode, nothing unavailable, each paint mode's brush with "
          "the size its own paint settings apply", marker="EXTERNAL STATE ON BPY: OK", timeout=180),

    Suite("test_blender_script_kit.py", BACKGROUND,
          "The reviewed-script kit: exact solids, cuts that refuse what they cannot prove, rows, self-checks",
          Report("results.json")),
    Suite("test_blender_script_kit_reviews.py", BACKGROUND,
          "The reviewed-script kit, its adversarial reviews' cases: refusals, reached parts, slots, checks, cutters",
          Report("results.json"),
          timing_headroom=TimingHeadroom(2.5, 1.28, 1.29, "sweep_ratio", "ratio")),
    Suite("test_blender_script_kit_support.py", BACKGROUND,
          "The kit's support check through the scene: decks, tables, shelves, walls, instances, real floats",
          Report("results.json"),
          timing_headroom=TimingHeadroom(1.5, 0.370, 0.585, "car_on_deck_s_normalized", "s")),
    Suite("test_blender_engine_preflight.py", BACKGROUND,
          "The engine preflight in Blender: its typed fixes through angelo_engine_fix's host route (the finding gone, "
          "one Undo step for all), the stale-fix refusal, and .glb and .fbx round trips that find units, leaf bones, "
          "dropped weights and local paths and leave nothing in the file",
          Report("results.json"), timeout=240, notes="No provider, account or network."),
    Suite("test_blender_bevel_edit.py", BACKGROUND,
          "Edit Bevels in Blender: held-out shapes (hexagonal prism, raised boss, acute wedge, tilted frustum) "
          "removed back to the sharp shape and rebuilt as Blender's bevel would, the agent's Object Mode route and "
          "its checks, shape keys refused, Edit Mode selection limiting the edit, no bevels on curved surfaces",
          Report("results.json"), timeout=240, notes="No provider, account or network."),
    Suite("test_blender_fbx_fixes.py", BACKGROUND,
          "FBX fixes in Blender: no export (FBX, Alembic, glTF, USD, OBJ, PLY, STL) names the .blend's folder; Strip "
          "Path writes image names only; ASCII and binary FBX import; native bones point at children with skin, pose "
          "and a bone-parented prop unchanged; the Python importer keeps a moving tip; Takes by Action Slot; a "
          "one-take profile's cut clip found and fixed",
          Report("results.json"), timeout=240, notes="No provider, account or network."),
    Suite("test_blender_pose_fcurve_dispatch.py", BACKGROUND,
          "Pose blending and pose-slide take a curve by what it writes: an add-on property named like a rotation "
          "blends as itself (the bone's rotation untouched); a curve at an index the rotation lacks doesn't mark it "
          "animated or slide it; real rotations still blend and slide; Pose Library Auto Key creates nothing on a "
          "bone the blend skipped",
          Report("results.json"), timeout=240, notes="No provider, account or network."),
    Suite("test_blender_fbx_texture_access.py", BACKGROUND,
          "FBX texture choices across the two importers, using generated models and pictures",
          Report("results.json"), timeout=480, notes="No provider, account or network."),
    Suite("test_blender_engine_export.py", BACKGROUND,
          "The engine export in Blender: every engine's FBX and glTF read back clean (no leaf bones, no local path, "
          "both clips); a lossy file's shape keys, cut clip and turned object found; one clip of several objects as "
          "one take; the host route's free-name publish",
          Report("results.json"), timeout=300, notes="No provider, account or network."),
    Suite("test_blender_shape_cut.py", BACKGROUND,
          "Shape Cut's Booleans in Blender: every operation's volume, a thin shell, an open mesh, a curved face, "
          "live cutters and arrays, the finishing order, apply-and-clean with a Mirror before and a slice piece",
          Report("results.json"), timeout=240, notes="No provider, account or network."),
    Suite("test_blender_face_rig.py", BACKGROUND,
          "Face Expressions in Blender: markers near a synthetic face's features, 52 ARKit keys on the face and its "
          "eyeball objects with every check passing, a person's key kept, a take keyed by any spelling, refusals; "
          "the bundled base meshes' heads recorded (development cases) with pictures",
          Report("results.json"), timeout=300, notes="No provider, account or network.", needs_opengl=True),
    Suite("test_blender_face_ownership.py", BACKGROUND,
          "Face Expressions keeps the person's work: a shared eye mesh refused, checks read from the keys, sculpted "
          "keys and the person's drivers kept, hand animation kept through a take and a rebuilt board; mirrored, "
          "uneven, linked, absolute-key and oversized meshes refused first; Up option; trust doubts recorded",
          Report("results.json"), timeout=300, notes="No provider, account or network."),
    Suite("test_blender_face_trust.py", BACKGROUND,
          "Face Expressions' v5 break-it classes: trust by who vouched (a caller's landmarks or forward unchecked, "
          "agent code cannot confirm, the person's Markers Look Right can), a take keeps hand keys, the board found "
          "through the Key (rename, copy, moved, own bone), linked data refused by every step, ownership through a "
          "Basis edit and an applied scale, a sheared head refused",
          Report("results.json"), timeout=300, notes="No provider, account or network."),
    Suite("test_blender_face_keys.py", BACKGROUND,
          "Face Expressions' v7 break-it classes: a local sculpt across or along a key's motion is kept, the person's "
          "switches refused to agent code, a renamed head's record still updated, a head copied alone gets its own "
          "board, a take replaces the earlier take whole, an extended driver is the person's, F3 asks past the bound",
          Report("results.json"), timeout=300, notes="No provider, account or network."),
    Suite("test_blender_face_safety.py", BACKGROUND,
          "Face Expressions' v11 break-it classes: Live survives an undo and keys its take, the card's Stop Live keeps "
          "an unkeyed take, closing the card always closes the port, a deleted head's Key is not saved with its "
          "board, a take onto a face whose board was deleted is refused",
          Report("results.json"), timeout=300, notes="No provider, account or network."),
    Suite("test_blender_face_live.py", BACKGROUND,
          "Live face capture in Blender: Live Link Face, text and JSON packets on loopback drive a face's keys and "
          "its control board, a recording keys one take from its start frame, a busy port is refused by number, "
          "Stop and a new file close the port",
          Report("results.json"), timeout=180, notes="No provider or account; UDP on loopback only."),
    Suite("test_blender_app_handlers.py", BACKGROUND,
          "App handlers after File > Open, the first open and the second: Flow's load reset still runs and Flow "
          "still counts scene edits, AI Motion sweeps a leftover work scene, and a Save and Restart watch ends with "
          "the asset-catalog setting put back; then a third open refuses a running Restart to Update helper, "
          "closes its stdin and reaps it",
          Report("results.json"), timeout=300, notes="No provider, account, network or GPU."),
    Suite("test_blender_addon_handlers_open.py", BACKGROUND,
          "Every app handler the add-on registers when enabled as it ships (background) is still registered after "
          "File > Open, the first open and the second, the same objects as often: Blender's own persistence rule "
          "decides (handlers registered later, during operations, are read by test_native_app_handlers)",
          Report("results.json"), timeout=300, notes="No provider, account, network or GPU."),
    Suite("test_blender_decals.py", BACKGROUND,
          "Decals in Blender: conforming on flat, curved, turned and held-out hosts (lift, shading normals, coverage), "
          "the host's UVs, colours and material slots carried, layers, following a move and a host edit, Cycles "
          "renders of a sticker, a relief and a rust patch, angelo.decal_place from words with its checks, bake-down "
          "and unbake",
          Report("results.json"), timeout=600, notes="No provider, account, network or GPU (Cycles on the CPU)."),
    Suite("test_blender_decal_bake_audit.py", BACKGROUND,
          "Decal bake-down by identity: the host's own materials kept through save, reopen, rename, deletion, slot "
          "changes and legacy receipts; outputs owned by their host (namesakes, re-bakes, a same-named successor, "
          "duplicates, shared meshes); the card's host, scene and view layer held through every pass, Cancel and "
          "Show Decals Again with other scenes current",
          Report("results.json"), timeout=900, notes="No provider, account, network or GPU (Cycles on the CPU)."),
    Suite("test_blender_decal_identity.py", BACKGROUND,
          "Decals' generated datablocks by identity: shared decal materials bound to their host and its material "
          "(renames and taken names, Project Decals Again), library images by their mark (namesakes, copies), the "
          "bake's temporary Emit graph removed by identity",
          Report("results.json"), timeout=300, notes="No provider, account, network or GPU."),
    Suite("test_blender_decal_pictures.py", BACKGROUND,
          "Decals from a person's own pictures: six saved pictures (PNG, JPEG, OpenEXR) added at once with the mask "
          "each calls for and the normal map recognised, angelo.decal_place with images on flat and held-out hosts, "
          "copies and a set in rows at one pixel density, the mask in the shader, a relief's normal map, a normal map "
          "sampled as data, Cycles bake-down, a renamed picture, save and reopen, a dropped pair and the card's "
          "choices",
          Report("results.json"), timeout=600, notes="No provider, account, network or GPU (Cycles on the CPU)."),
    Suite("test_blender_decal_bake_windows.py", GUI,
          "The Decal Bake card with two windows (A and B), its steps in Blender's timers and its clicks through the "
          "card's scene gate: a bake with no switch and one switched mid-bake bake in the card's scene and view "
          "layer, the other scene untouched; Show Decals Again is refused from a window on another scene and shows "
          "the decals in B once back; Undo and Redo of both restore the records, token and outputs exactly",
          Report("decal-bake-windows.json"), timeout=480, default_chat=True,
          notes="Cycles on the CPU; no account, network or GPU."),
    Suite("test_blender_decals_card.py", GUI,
          "Decals by hand in Director: the + menu row (Model > Decals), the card's drawn library and its Signs, Place "
          "on a Surface starting the hand tool, a click placing the decal on the crate with its checks passing and "
          "the view showing it, Esc ending the tool, Undo and Redo, G re-fitting the decal, Bake into Textures and "
          "Show Decals Again",
          Report("decals-card.json"), timeout=480, event_simulate=True, default_chat=True,
          notes="Cycles on the CPU for the bake; no account, network or GPU."),
    Suite("test_blender_decal_pictures_gui.py", GUI,
          "Decals from your own pictures in Director: Add Pictures through Blender's file browser (every picture "
          "selected) opening Your Pictures with a tile each, Where it shows > Dark Parts, Place on a Surface and a "
          "click on the crate with its checks passing and the view showing it, Esc, Undo and Redo, Place All and a "
          "native file drop's Use as decals from a Solid view, and the agent's script approved on its card",
          Report("decal-pictures-gui.json", require_complete_phase=True), timeout=600, event_simulate=True,
          default_chat=True, platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS,
          notes="The stand-in codex app-server (fake_provider_cli.py) makes the agent's scripted call; no account, "
                "network or GPU."),
    Suite("test_blender_uv_layout.py", BACKGROUND,
          "UV Layout and Pack Islands' Search in Blender: search never looser and repeatable, density on target and "
          "spilling to tiles, mip-safe gaps, stacked congruent parts, a tile per group, kit.uv_layout's receipt",
          Report("results.json"), timeout=300, notes="No provider, account or network."),
    Suite("test_blender_stock_modifier_relations.py", BACKGROUND,
          "Two stock modifier relation fixes in Blender: switching only a Boolean's Operand Type to Collection cuts "
          "once only the collection's cutter moves into the target; a Mask whose linked armature's library is gone "
          "reopens as an Empty placeholder and evaluates (one face kept, none once cleared)",
          Report("stock-modifier-relations.json"), timeout=120, notes="No provider, account or network."),
    Suite("test_blender_uv_layout_sessions.py", BACKGROUND,
          "UV Layout cleanup with independent edit sessions: pending exclusions, a mixed layer, a held layer that "
          "lost the layout meshes, and selection restored on cancel and success",
          Report("uv-layout-sessions.json"), notes="No provider, account or network."),
    Suite("test_blender_detail_insert.py", BACKGROUND,
          "Insert Detail in Blender: a box, an open-based button and a ring put into a cylinder's side and a slab, "
          "following the surface, one closed solid grown by the detail, the seam keeping the old shading, the "
          "source copy kept hidden, refusals",
          Report("results.json"), timeout=240, notes="No provider, account or network."),
    Suite("test_blender_detail_insert_review.py", BACKGROUND,
          "Insert Detail regressions for material slots, loose geometry, shared bindings, atomic source disposition, "
          "private Exact evaluation, evaluated detail admission, reflected operands, base rims, sheet and seam "
          "ownership, remote geometry, protected fans, strict cavity containment and dense-geometry timings",
          Report("results.json"), timeout=240, notes="No provider, account or network."),
    Suite("test_blender_oneshot_bevel_checks.py", BACKGROUND,
          "The bevel one-shot tests' graders on known answers: each start state and a wrong answer a person could "
          "give (a modifier on the old bevels, a plain union, a join without one) fail; the stock-Blender stand-in "
          "and Edit Bevels / Insert Detail pass",
          Report("results.json"), timeout=300, notes="No provider, account or network."),
    Suite("test_blender_detail_insert_gui.py", GUI,
          "Insert Detail in Director: the + menu's operator sets a vent into a smooth tank (one object, blended "
          "seam), one Undo puts both back, and a run with no detail selected is refused with nothing changed",
          Report("detail-insert-gui.json", require_complete_phase=True), timeout=240, event_simulate=True,
          default_chat=True, notes="No provider, account or network."),
    Suite("test_blender_bevel_edit_card_gui.py", GUI,
          "The Edit Bevels card in Director: measured values, segments, width steps, shape and a typed width each "
          "previewed exactly, a bad width's error, Cancel, Apply and Remove each with one Undo, no bevels found, "
          "nothing sharp, a sharp box beveled from the card, shape keys, twice the scale, and an Edit Mode selection "
          "scoping the card",
          Report("bevel-edit-card-gui.json", require_complete_phase=True), timeout=300, event_simulate=True,
          default_chat=True, notes="No provider, account or network."),
    Suite("test_blender_bevel_edit_preview_gui.py", GUI,
          "Edit Bevels Workbench and EEVEE preview/Apply pixels and picking, mode and view ownership, preview "
          "admission, lifetime, queued and preempted sessions, displacement, and saving with a preview open",
          Report("bevel-edit-preview-gui.json", require_complete_phase=True), timeout=260, event_simulate=True,
          default_chat=True, notes="No provider, account or network."),
    Suite("test_blender_bevel_edit_card_states_gui.py", GUI,
          "Every state of the Edit Bevels card in English, German and Arabic (no mesh, found, a preview, As Now, "
          "none found, nothing sharp, new bevels, shape keys, some and all refused, applied), each card covering at most 15% of "
          "its mesh as drawn (card-kit CK-1)",
          Report("bevel-edit-card-states-gui.json", require_complete_phase=True), timeout=480, event_simulate=True,
          default_chat=True, notes="No provider, account or network.",
          variants=(Variant("default", (), "The suite's own window"),
                    Variant("narrow", (), "A narrow 1024 x 700 window: every state in English, German and Arabic",
                            (1024, 700)))),
    Suite("test_blender_bevel_edit_gui.py", GUI,
          "Edit Bevels' drag in Edit Mode: moving widens, scrolling adds segments and P rounds a crate's bevels, a "
          "click keeps it, one Undo puts it back, and Esc leaves the mesh as it was",
          Report("bevel-edit-gui.json", require_complete_phase=True), timeout=240, event_simulate=True,
          notes="No provider, account or network."),
    Suite("test_blender_bevel_edit_proof_gui.py", GUI,
          "Edit Bevels and Insert Detail in one window: selection, drag, card Apply, Soften, and Follow Surface "
          "on and off with exact Undo and Redo, plus refusals and cancelled previews with no Undo step",
          Report("bevel-edit-proof-gui.json", require_complete_phase=True), timeout=360, event_simulate=True,
          default_chat=True, notes="No provider, account or network."),
    Suite("test_blender_pixel_art.py", BACKGROUND,
          "Pixel Art in Blender: an even texel density on the PixelArt map, islands on the texel grid, nearest "
          "sampling, any material's look baked into a palette, a fixed palette, refusals that leave nothing, the "
          "agent's EXEC route and receipt, the guide's example through the executor (confined, approved), the native "
          "texel writer, the export (and the person's export after a script: a new palette, a link or folder at its "
          "name, an unconfirmed or confirmed palette of theirs, the size limit, a failure halfway), held-out meshes",
          Report("results.json"), timeout=300, harness=True, notes="No provider, account or network."),
    Suite("test_blender_pixel_art_export_faults.py", BACKGROUND,
          "Pixel Art export: the second replacement fails after the PNG lands (palette kept and temporaries "
          "cleaned), hard links, unreadable and oversize sources, and the object and image bound to the export",
          Report("pixel-art-export-faults.json"), notes="No provider, account or network."),
    Suite("test_blender_pixel_art_colour.py", BACKGROUND,
          "Pixel Art in Rec.709, ACEScg and Rec.2020: swatch painting and Pick, bake and float read-back, PNG and "
          "GPL agreement, the surface cache across stroke end and geometry changes, and a timed 400k-corner hover",
          Report("results.json"), timeout=300, notes="No provider, account or network."),
    Suite("test_blender_pixel_art_native.py", BACKGROUND,
          "Native Pixel Pencil: Undo step and document lifetime, image sources and coordinate formats, "
          "masked scanlines, and a timed 2048² fill restored exactly by Undo",
          Report("results.json"), timeout=300, serial=True, harness=True, notes="No provider, account or network."),
    Suite("test_blender_pixel_art_tasks.py", BACKGROUND,
          "The live eval's pixel-art set without a provider: each prop fails pixel_art_on as built and passes after "
          "Pixel Art with the prompt's settings; uneven texels, a remeshed prop and a wrong palette fail",
          Report("results.json"), timeout=300, notes="No provider, account or network."),
    Suite("test_blender_pixel_art_unfold.py", BACKGROUND,
          "Pixel Art's unfold on curved meshes at several densities and snaps: no overlap, no more islands than "
          "Smart UV Project plus its folded faces, the person's ToolSettings kept, and a too-wide pack after an "
          "unfold starting the unwrap again",
          Report("results.json"), timeout=300, notes="No provider, account or network."),
    Suite("test_blender_pixel_art_gui.py", GUI,
          "The Pixel Pencil by hand: a drag paints one unbroken, one-texel line of the palette's colour, Ctrl+Z "
          "and Ctrl+Shift+Z take the stroke back and bring it back in one step, Ctrl-click picks, Fill floods, Erase, "
          "the Image Editor's paint mode",
          Report("pixel-art-gui.json", require_complete_phase=True), timeout=300, event_simulate=True,
          notes="No provider, account or network."),
    Suite("test_blender_pixel_art_card_director_gui.py", GUI,
          "The Pixel Art card in Director: the + menu's Model > Pixel Art opens it on the active mesh; clicks choose "
          "the pixel size, a palette (colours greyed) and Automatic again, 16 colours and the UVs; Make Pixel Art sets "
          "the mesh up, starts the Pixel Pencil and shows the texture in the corner; a refusal stays on the card; "
          "Escape closes it",
          Report("pixel-art-card.json", require_complete_phase=True), timeout=480, event_simulate=True,
          default_chat=True, notes="No provider, account or network.",
          variants=(Variant("en", (), "English"),
                    Variant("de", (("ANGELO_PIXEL_QA_LANGUAGE", "de_DE"),), "German: the longest labels"),
                    Variant("ja", (("ANGELO_PIXEL_QA_LANGUAGE", "ja_JP"),), "Japanese: no spaces to wrap at"),
                    Variant("ar", (("ANGELO_PIXEL_QA_LANGUAGE", "ar_EG"),), "Arabic: the card mirrors"),
                    Variant("narrow", (), "A narrow 1024 x 700 window", (1024, 700)),
                    Variant("scale2", (("ANGELO_PIXEL_QA_SCALE", "2"),), "Resolution Scale 2x: the card follows it"))),
    Suite("test_blender_pixel_art_export_director_gui.py", GUI,
          "Export Pixel Art Texture in the confined app, Director, before and after a script region: the browser "
          "opens on the document's PNG; a palette of the person's where the export's goes is named in it and replaced "
          "only with Replace Palette File ticked in that run, and unticked nothing is written; ticked, the PNG is at "
          "the chosen scale and nothing half-written is left",
          Report("pixel-art-export.json", require_complete_phase=True), timeout=300, event_simulate=True,
          default_chat=True, notes="No provider, account or network."),
    Suite("test_blender_uv_layout_gui.py", GUI,
          "UV Layout by hand: each pack runs as Pack Islands' job while the interface keeps going, Esc stops "
          "the layout and puts every UV back, and so does closing its window mid-pack (the runner's cancel)",
          Report("uv-layout-gui.json", require_complete_phase=True), timeout=300, event_simulate=True,
          notes="No provider, account or network."),
    Suite("test_blender_uv_inspect_gui.py", GUI,
          "UV inspection by hand: the + menu's row opens UV Editing with the overlay on, its counts equal the API's "
          "over both objects, the overlap is red in a screenshot and switching it off removes the red with the counts "
          "kept, moving UVs updates it, Select Inspected selects the mirrored face; 160k-face timing observed",
          Report("uv-inspect-gui.json", require_complete_phase=True), timeout=300,
          notes="No provider, account or network."),
    Suite("test_blender_uv_layout_job.py", GUI,
          "The agent's UV_LAYOUT job: admission, progress, the scene guard, a done receipt with the person's mode, "
          "selection and settings back, one Undo, and a cancel that puts every UV back",
          Report("uv-layout-job.json", require_complete_phase=True), timeout=300,
          notes="Stand-in conversation; no provider, account or network."),
    Suite("test_blender_script_booleans.py", BACKGROUND,
          "A script's Booleans measured where the executor runs it: applied and live rows, the facts at the extremes, "
          "bpy.ops put back, and the kit's crowded and retried cuts proving the volume they removed",
          Report("script-booleans.json"), timeout=240, notes="No provider, account or network.", harness=True),
    Suite("test_blender_script_operator_time.py", BACKGROUND,
          "Where a script's time went in bpy.ops, through the executor: real calls counted and named, the cost fact, "
          "a failed script, the Boolean observer stacked, a kept callable, bpy.ops put back",
          Report("script-operator-time.json"), timeout=240, notes="No provider, account or network.", harness=True),
    Suite("test_blender_script_parent_inverse.py", BACKGROUND,
          "A parent-inverse statement reads its parent's current matrix: the recorded car, fresh, keyed, many parts",
          Report("results.json"),
          timing_headroom=TimingHeadroom(5.0, 0.063, 0.080, "many_200_parts_s", "s")),
    Suite("test_blender_stage_weight_settings.py", BACKGROUND,
          "A staged vertex group operator reads the person's Auto Normalize and Weight, compared with Blender directly",
          Report("results.json")),
    Suite("test_blender_stage_rigidbody_isolation.py", BACKGROUND,
          "Program staging and Bake Maps comparison copies never join live Rigid Body World object/constraint or "
          "scene-system collections or outdate live simulated/baked point caches on commit, cancel, or refusal; "
          "library overrides and RB production admission refuse before staging",
          Report("results.json"),
          notes="Requires a full-feature build with Bullet physics (WITH_BULLET); no provider, account, or network."),
    Suite("test_blender_compositor_stack.py", BACKGROUND,
          "The compositor effects a render runs: stack order, flags keyed, driven or on an NLA strip, paths by name, "
          "Render Layers in a group", Report("results.json")),
    Suite("test_blender_gpu_subdivision_status.py", BACKGROUND,
          "GPU subdivision status: NO_GPU before the GPU starts, then GPU, NOT_LAST, SPLIT_NORMALS and "
          "NOT_EVALUATED on held-out meshes and stacks, copied to the original, reset when a file is read",
          Report("results.json"), needs_opengl=True),
    Suite("test_blender_grant_inventory.py", BACKGROUND,
          "The grant inventory against the live operator registry and C's denied-operator list",
          Report("results.json")),
    Suite("test_blender_script_api_removed.py", BACKGROUND,
          "The removed-API table against Blender's own RNA: removed names absent, replacements present",
          Report("results.json")),
    Suite("test_blender_select_through.py", BACKGROUND,
          "Select Through: off by default, saved per viewport, offered where it changes selection, no default key",
          Report("results.json")),
    Suite("test_blender_game_ready_check.py", BACKGROUND,
          "The game-ready check: nothing loaded while unused, the bundled meshoptimizer found and checked, bad "
          "arguments refused without a crash, native kernels equal to the brute-force reference, seams kept, Decimate "
          "equal to the modifier, every fact and the scene unchanged through the host route, skinned meshes",
          Report("results.json"), timeout=300, notes="No provider, account or network."),
    Suite("test_blender_flesh.py", BACKGROUND,
          "Flesh modifier: placement and measuring, no change when straight, a visible bend within its bounds, "
          "Strength and Collider Influence, the same at another scale and density, deterministic, colliders (nothing "
          "left inside, a bulge ring, a thin collider's far side), a firm vertex group, save/reload, and both bundled "
          "bodies rigged and posed sitting on a seat, visible at knee and elbow",
          Report("results.json"), timeout=600, notes="Bundled Human Base Meshes on a fixture rig; no provider."),
    Suite("test_blender_flesh_agent.py", BACKGROUND,
          "Flesh as the agent reaches it: an unmeasured body's modifier measures itself and matches a measured one; "
          "typed modifier_add FLESH on a stage (settings, colliders by collection, refusals, nothing left inside a "
          "still collider of the person's scene)",
          Report("results.json"), timeout=300, notes="No provider, account or network."),
    Suite("test_blender_flesh_reads.py", BACKGROUND,
          "What a Flesh collider reads besides itself: its texture fenced at commit and part of the body's revision, the "
          "scene's time mapping for a Build collider, a linked collider whose pivot no scene holds and a library "
          "override, a transform refused while a Text collider is in the collection and committed after, charges "
          "at least what Blender builds (Remesh stacks, filled outlines, a Curve with bevel and taper objects), a "
          "control rig followed through an Armature constraint's targets, an unreadable Shrinkwrap target offering "
          "the assignment for detaching (clear and remove)",
          Report("results.json"), timeout=300, notes="Generic shapes only; no provider, account or network."),
    Suite("test_blender_flesh_inputs.py", BACKGROUND,
          "What a Flesh collider's inputs may change and how refusals explain themselves: an empty mesh into an "
          "octree Remesh passes through (alone and as a staged collider), a displacement image "
          "reloaded after an accepted preview refuses the commit, a control rig's Rest Position changes the body's "
          "revision, a rig the body and a garment collider share as a declared read is admitted, and a free profile "
          "handle, an unstageable collider under Apply and the colliders' budget share are each refused naming the "
          "collider and the way out",
          Report("results.json"), timeout=300, notes="Generic shapes only; no provider, account or network."),
    Suite("test_blender_flesh_rules.py", BACKGROUND,
          "Flesh's rules for what it reads and changes: bad stored thickness never reaches a position, overlapping "
          "colliders both left, a flat collider presses, reordered vertices refused, Apply with Subdivision after, "
          "colliders only from the evaluated scene, an empty named vertex group; scene and shared collider "
          "collections never changed, reciprocal colliders refused, a preflight before any write, the card's "
          "bodies by identity",
          Report("results.json"), timeout=300, notes="Generic shapes only; no provider, account or network."),
    Suite("test_blender_flesh_unblocks.py", BACKGROUND,
          "Flesh 2.4.0 unblocks: contact-free APPLY edits of a Flesh body with blocked or over-budget colliders "
          "(while contact-dependent edits, PREVIEW, evaluated checks and collider-collection writes stay refused), "
          "per-collider AABB culling-aware contact charge bounds (separated, posed rig, partial overlap, staged "
          "transform into overlap, unbounded fail-closed, transformed/parented/nested), and newly bounded Voxel "
          "Remesh prefixes and Array FIT_LENGTH/FIT_CURVE stacks",
          Report("results.json"), timeout=300, notes="Generic shapes only; no provider, account or network."),
    Suite("test_blender_tension_map.py", BACKGROUND,
          "Tension modifier: closed-form strain on stretched, squashed and sheared grids, shape-key and captured rest "
          "shapes, an armature bend, placement after the deform-only modifiers with Rest Position, refused built-in "
          "names, Cycles reading the attribute, save/reload, overlay defaults, the agent's generic settings",
          Report("results.json"),
          timing_headroom=TimingHeadroom(0.02, 0.00036, 0.00075, "pole_40k_modifier_s", "s")),
    Suite("test_blender_select_through_draw.py", BACKGROUND,
          "Select Through's drawing: hidden selected elements shown only where they are, no other pixel changes, "
          "X-ray unchanged, edit-mesh drawing untouched; draw time off/on",
          Report("results.json"), needs_opengl=True),
    Suite("test_blender_uv_checker_draw.py", BACKGROUND,
          "Viewport UV checker: defaults by versioning, every pattern drawn with no data-block made or saved, UV map "
          "choice and missing maps, live Edit Mode edits, UDIM, texel density, stretch, flipped, selected only, "
          "X-ray; draw time off/on on a heavy scene",
          Report("results.json"), needs_opengl=True),
    Suite("test_blender_uv_inspect.py", BACKGROUND,
          "UV inspection: overlaps across objects checked together, stacks not overlaps, flipped faces, bounds against "
          "the allowed UDIM tiles, padding by texture size and mip levels, hidden faces, Edit Mode read from the "
          "edit mesh, Select Inspected, the editor's settings and defaults; dense-grid analysis time observed",
          Report("results.json")),
    Suite("test_blender_color_grid_threads.py", BACKGROUND,
          "Color Grid images made at once on Cycles' loading threads (stamping on) equal one made alone: the labels "
          "never share a font across threads; crashed in blf_font_draw_buffer before the fix",
          Report("results.json"), timeout=600),
    Suite("test_blender_color_grid_font_reload.py", BACKGROUND,
          "The first Color Grid of a session made on Cycles' threads while another thread reloads the interface fonts: "
          "its labels' font is private before it is published, so every grid has its labels and equals one made alone",
          Report("results.json"), timeout=600),
    Suite("test_blender_voxel_remesh_guard.py", BACKGROUND,
          "Voxel remesh guard: too small a size is refused at once from scripts, Sculpt Mode and the modifier, "
          "a fitting size runs near the estimate, a new modifier's size follows the object",
          Report("results.json"), timeout=420,
          timing_headroom=TimingHeadroom(2.0, 0.044, 0.061, "modifier_refusal_s", "s"),
          notes="Runs one remesh of up to 10 million vertices (several GB)."),
    Suite("test_blender_rigid_body_teardown.py", BACKGROUND,
          "Rigid bodies joined by a constraint are freed in any order: Undo and Redo across a simulation, loading a "
          "file, an object of a constraint or of a body removed while the world lists it, two scenes that both "
          "simulate; each order in its own process with freed memory filled where the platform can",
          Report("results.json"), timeout=900,
          notes="Five child processes of the binary. No provider, account or network."),
    Suite("test_blender_path_without_segment.py", BACKGROUND,
          "A path whose points sit at one place: text on it keeps a finite, straight layout and texture space; "
          "Spline IK and Follow Path on it pose finitely; text on a real path still bends",
          Report("results.json"), notes="No provider, account or network."),
    Suite("test_blender_ptcache_ownerless.py", BACKGROUND,
          "A rigid body world's point cache (no owning object) from scripts: its disk cache stays in memory and "
          "writes nothing, name/index/external and the ptcache operators are safe; an object's disk cache is unchanged",
          Report("results.json"), options_env=("ANGELO_PTCACHE_CASE",), notes="No provider, account or network."),
    Suite("test_blender_evaluation_repeatable.py", BACKGROUND,
          "Re-evaluating an unchanged object gives the same bits wherever the heap puts its elements: two meshes "
          "under 25 modifier and geometry-node evaluators, Bevel's UV merge among them",
          Report("results.json"), notes="No provider, account or network."),
    Suite("test_blender_bmesh_operator_order.py", BACKGROUND,
          "BMesh operators give one element order across four processes: those that iterate a mapping slot "
          "(extrude region and edges, spin, solidify, the UV sphere, bmesh.ops map results) or free and split "
          "from a pointer set (bevel then triangulate, an uneven grid fill, Weld Edges into Faces), and a Float "
          "boolean with a UV sphere cutter (stock 5.2 differed every run)",
          Report("results.json"), timeout=600,
          notes="Four child processes of the binary. No provider, account or network."),
    Suite("test_blender_metal_safe_list_exit.py", BACKGROUND,
          "Metal's buffer pool releases a safe-free list's chained chunks at exit: 24,576 GPU buffers freed just "
          "before quitting leave no unfreed memory",
          Report("results.json"), needs_opengl=True,   # gpu.init(): skipped where no GPU driver is (as every such suite).
          notes="Metal only; another backend writes a note and passes."),
    Suite("test_blender_upstream_relations.py", BACKGROUND,
          "ViewLayer.angelo_upstream from Python: the (status, records) tuple, records as session UID, ID type "
          "and node type, NO_GRAPH, RELATIONS_STALE then OK, UNDECLARED_READS, NOT_MAIN_THREAD, an evaluated copy "
          "refused; a generated Rigify rig and a mesh skinned to it, custom shapes never upstream, cost per call",
          Report("results.json"), timeout=600, notes="Enables the bundled Rigify; no provider, account or network."),
    Suite("test_blender_depsgraph_update_recalc.py", BACKGROUND,
          "DepsgraphUpdate.angelo_recalc from real updates: selection reports SELECT, a location edit TRANSFORM, "
          "a material setting SHADING, and no reported update has an empty set",
          Report("results.json"), notes="No provider, account or network."),
    Suite("test_blender_upstream_fix_backports.py", BACKGROUND,
          "Blender fixes taken from upstream main ahead of the base release: an imported OBJ has an active vertex "
          "group, a USD prim that resets the transform stack ignores its ancestors, a Geometry Nodes bake that "
          "cannot write its files reports an error, and a kept Cycles session renders what a new one does after "
          "the denoiser's guiding passes change (on the CPU, and with the GPU denoisers where the machine has a "
          "Cycles GPU device)",
          Report("results.json"), timeout=1200,   # A GPU machine loads Cycles' kernels for its device first.
          notes="Renders 64 to 96 pixel pictures in Cycles, on the CPU and on a GPU device when there is one. No "
          "provider, account or network."),
    Suite("test_blender_cycles_reset_render.py", BACKGROUND,
          "A Cycles setting changed from Python reaches the next Persistent Data render of the same frame, assigned "
          "or reset with property_unset (Stop Sooner When Denoising: on changes the picture, a reset or False gives "
          "the off picture back)",
          Report("cycles-reset-render.json"), timeout=600,
          notes="Six real Cycles CPU renders of the factory scene at 96 pixels in one process; no job, window, "
                "provider or account."),
    Suite("test_blender_cycles_device_default.py", BACKGROUND,
          "Cycles' scene device defaults to GPU (a saved CPU stays CPU) and Angelo lists devices in a child process",
          Report("results.json"),
          timing_headroom=TimingHeadroom(0.05, 0.0004, 0.0006, "saved_apply_s", "s"),
          notes="Lists this machine's GPU devices in a child of the app; no render."),
    Suite("test_blender_stage_storage.py", BACKGROUND,
          "Adaptive stage files and closed native Main ownership/lifecycle",
          Report("results.json")),
    Suite("test_blender_borrowed_materials.py", BACKGROUND,
          "Materials a material-blind program reads in place: closed stages, live users, stale refusals",
          Report("results.json")),
    Suite("test_blender_borrowed_materials_animation.py", BACKGROUND,
          "Review repro: a staged object's Action writing through its slot into a borrowed live material",
          Report("results.json")),
    Suite("test_blender_borrowed_materials_lifecycle.py", BACKGROUND,
          "Review pins: preview accept, inspection, recalc, failed suspension, removed groups, save while waiting",
          Report("results.json")),
    Suite("test_blender_borrowed_materials_data_animation.py", BACKGROUND,
          "Review repro: Grease Pencil or hair data with an Action fails a move as INTERNAL_ERROR",
          Report("results.json")),
    Suite("test_blender_borrowed_materials_review2.py", BACKGROUND,
          "Review pins: animated dependencies, shared users, races while waiting, reader refusals, ID budget",
          Report("results.json")),
    Suite("test_blender_borrowed_materials_closure.py", BACKGROUND,
          "Every object data type in the closure: GP/hair animation, layer parents, surfaces, curve borrowing",
          Report("results.json")),
    Suite("test_blender_borrowed_materials_final_review.py", BACKGROUND,
          "Review pins: no stage evaluation before finish_stage, element views, the reader size gate, repoints",
          Report("results.json")),
    Suite("test_blender_borrowed_materials_shared_slots.py", BACKGROUND,
          "One private copy per live material of an object when a borrowing stage is privatized (inspection, "
          "owns_animated), DATA and OBJECT slots included",
          Report("results.json")),
    Suite("test_blender_review_gp_layer_parent_swap.py", BACKGROUND,
          "Review repro (pre-existing): a Grease Pencil data swap with a parented layer is refused, not UNKNOWN",
          Report("results.json")),
    Suite("test_blender_native_depsgraph.py", BACKGROUND,
          "Native evaluation, constraints, animation, visibility, cycles, Undo and reload",
          Report("results.json")),
    Suite("test_blender_native_graph_lifecycle.py", BACKGROUND,
          "Render visibility, linked collection instances and graph rebuild/reload",
          Report("results.json"), serial=True, needs_opengl=True),
    Suite("test_blender_gpu_subdivision_status_gui.py", GUI,
          "GPU subdivision status in the Modifiers panel: plain, Smooth by Angle after it, before it; screenshots "
          "and edit-and-redraw times per state",
          Report("gpu-subdivision-status-gui.json", require_complete_phase=True)),
    Suite("test_blender_subdiv_uploads.py", GUI,
          "Subdivision loose geometry, edit/paint overlays and exact viewport pixels",
          Report("results.json"), serial=True),
    Suite("test_blender_action_audit_fixes.py", BACKGROUND, "Production-route action audit regressions",
          Report("action-audit-fixes.json", "all_passed")),
    Suite("test_blender_program_material_slots.py", BACKGROUND, "A material appended after a step that changed "
          "its object's slots is refused clearly; a staging failure is a correctable refusal",
          Report("program-material-slots.json", "all_passed")),
    Suite("test_blender_action_kernels.py", BACKGROUND, "Native action kernels on private staged data",
          marker="ANGELO_ACTION_KERNELS_TEST_OK",
          timing_headroom=TimingHeadroom(2.0, 0.0262, 0.0375, "unwrap_work_bound_s", "s")),
    Suite("test_blender_agent_task_eval.py", BACKGROUND, "26 staged native programs graded by host checks",
          Report("agent-task-eval.json")),
    Suite("test_blender_agent_workspace_ui.py", GUI, "Workspace UI, approvals, staging, Undo and restore",
          Report("agent-workspace-ui.json"), event_simulate=True),
    Suite("test_blender_angelo_startup.py", GUI, "Remembered Manual startup and Studio launch",
          Report("startup-qa.json", require_complete_phase=True), default_chat=True, platforms=("darwin",),
          platform_reason="Checks the macOS app bundle identity (Angelo.app and its Info.plist)."),
    Suite("test_blender_api_lookup.py", BACKGROUND, "Read-only installed API introspection",
          Report("results.json")),
    Suite("test_blender_capability_where.py", BACKGROUND,
          "A capability lookup points at the running build's operators: Distribute unregistered is never pointed at",
          Report("capability-where.json")),
    Suite("test_blender_keymap_event_types.py", BACKGROUND,
          "No key-map item takes the input method's composition events (Event.type only): the key-map editor's "
          "list, KeyMapItem.type of every map type and keymap_items.new refuse them",
          Report("keymap-event-types.json")),
    Suite("test_blender_api_providers.py", GUI, "Provider settings, forms, the Gemini subscription notice and picker with synthetic health",
          Report("api-providers.json", require_complete_phase=True), harness=True),
    Suite("test_blender_api_tls.py", LIVE, "Unauthenticated HTTPS probes of real provider endpoints",
          Report("api-tls.json", env="ANGELO_PROVIDER_QA_REPORT"), window=False,
          notes="Network access to third-party provider endpoints; no keys or billing."),
    Suite("test_blender_app_identity.py", GUI, "Default user folders, bundle identity, Help menu, About and splash",
          Report("fixture/app-identity.json"), marker="ANGELO_APP_IDENTITY_OK", timeout=420, event_simulate=True,
          host_args=("--binary", "{binary}", "--out", "{qa}/fixture"),
          notes="Host-Python driver; launches one background and one window process itself with only HOME-style "
                "isolation (no BLENDER_USER_* override) so the product's real default folders are exercised."),
    Suite("test_blender_godot_link_e2e.py", BACKGROUND,
          "Godot live link end to end: a .glb and a .blend asset through Angelo -b and a headless Godot editor",
          Report("fixture/report.json"), host_args=("--binary", "{binary}", "--out", "{qa}/fixture"),
          inputs=("godot",), options_env=("ANGELO_QA_GODOT",), serial=True, platforms=("darwin",),
          platform_reason="The harness writes Godot's macOS editor-settings path; the plugin itself is cross-platform.",
          timeout=600, notes="Host-Python driver; needs Godot 4.4+ (ANGELO_QA_GODOT)."),
    Suite("test_blender_godot_link_busy.py", BACKGROUND,
          "Godot live link while Godot imports: saves in a burst, during a slow import, across a link switch, and past "
          "the re-import give-up, through Angelo -b and a headless Godot editor",
          Report("fixture/report.json"), host_args=("--binary", "{binary}", "--out", "{qa}/fixture"),
          inputs=("godot",), options_env=("ANGELO_QA_GODOT",), serial=True, platforms=("darwin",),
          platform_reason="The harness writes Godot's macOS editor-settings path; the plugin itself is cross-platform.",
          timeout=480, notes="Host-Python driver; needs Godot 4.4+ (ANGELO_QA_GODOT)."),
    Suite("test_blender_headless_busy_card.py", GUI,
          "The person's launch while a hidden session doesn't come up: Angelo's card, End it, Return and Escape",
          Report("headless-busy-card.json", require_complete_phase=True), event_simulate=True, state_in_qa=True,
          timeout=300, variants=(Variant("window", (), "The machine's own window"),
                                 Variant("narrow", (), "A 1024 x 700 window", (1024, 700)))),
    Suite("test_blender_crash_gpu_card.py", GUI,
          "Crash dialog after a crash in the graphics driver: Restart with OpenGL on Vulkan, nothing on Metal",
          Report("crash-gpu-card.json", require_complete_phase=True), event_simulate=True),
    Suite("test_blender_extension_row_drawers.py", GUI,
          "Extensions list in a window with an add-on's 5.2-shaped row drawer (BlenderKit, #166392)",
          Report("extension-row-drawers.json", require_complete_phase=True)),
    Suite("test_blender_game_physics_gui.py", GUI,
          "Game Physics in a window: the Physics tab's panel, the + menu row and its popup, Edit Fitted Size",
          Report("game-physics-gui.json", require_complete_phase=True)),
    Suite("test_blender_twist_limits_gui.py", GUI,
          "Twist limits in a window: the + menu's Rig row, the armature's Twist Limits panel empty and filled on a "
          "generated Rigify rig, finger and toe limits, toe sliders and Undo",
          Report("twist-limits-gui.json", require_complete_phase=True)),
    Suite("test_blender_godot_physics_e2e.py", BACKGROUND,
          "Game physics end to end: held-out models marked in Angelo and imported by real Godot editors, headless; "
          ".blend files through Angelo as Godot's Blender",
          Report("fixture/report.json"), host_args=("--binary", "{binary}", "--out", "{qa}/fixture"),
          inputs=("godot", "physics_heldout"), options_env=("ANGELO_QA_GODOT", "ANGELO_QA_PHYSICS_ASSETS"),
          serial=True, platforms=("darwin",),
          platform_reason="The harness writes Godot's macOS editor-settings path for the .blend imports.",
          timeout=900, notes="Host-Python driver; needs Godot 4.4+ editors (ANGELO_QA_GODOT, several joined by ':'; "
                             "default /Applications/Godot.app) and held-out .glb models (ANGELO_QA_PHYSICS_ASSETS; "
                             "default: the pinned set, fetched into the runner's cache by native_suite_inputs)."),
    Suite("test_blender_godot_link_gui.py", GUI,
          "Godot live link in Director: + menu, request card variants, Open, status bar, live edit to a headless Godot",
          Report("godot-link-gui.json", require_complete_phase=True), default_chat=True,
          inputs=("godot",), options_env=("ANGELO_QA_GODOT",), serial=True, platforms=("darwin",),
          platform_reason="The harness writes Godot's macOS editor-settings path; the plugin itself is cross-platform.",
          timeout=420, harness=True),
    Suite("test_blender_engine_suggest_gui.py", GUI,
          "Feature discovery in Director: + menu engine rows, a real headless Godot detected, the one-time suggestion "
          "card, the agent's note and FEATURES lookup, angelo_app_feature, Unity/Unreal plugin installs, the picker",
          Report("engine-suggest-gui.json", require_complete_phase=True), default_chat=True,
          inputs=("godot",), options_env=("ANGELO_QA_GODOT",), serial=True, platforms=("darwin",),
          platform_reason="Detects a real Godot editor through macOS's process table (Windows' reader is host-tested).",
          timeout=420, harness=True, event_simulate=True),
    Suite("test_blender_about_card.py", GUI, "About Angelo card from the Angelo menu: text, links, Close; en, ar, large scale",
          Report("about-card.json", require_complete_phase=True), default_chat=True),
    Suite("test_blender_custom_endpoints.py", GUI,
          "An organization's model server: listed from the console, the key sheet, Test connection against a local "
          "fake server, ready with the untested label, seat removed and given back, sign-out forgets the key",
          Report("custom-endpoints.json", require_complete_phase=True), event_simulate=True),
    Suite("test_blender_addon_server_startup.py", BACKGROUND,
          "AllowAddOnServers: a startup script of the person's own scripts folder can't open a server at import, at "
          "register or on a thread, nor a --python-expr after start-up; Angelo's own server opens; without the "
          "policy all open (two child background Angelos)",
          Report("addon-server-startup.json"), timeout=600),
    Suite("test_blender_app_policy.py", GUI,
          "An organization's AI app and add-on policy from the console: External AI apps locks a refused app's row "
          "and says apps may only look, the managed notice lists both, an add-on's listening socket is refused, "
          "sign-out lifts it",
          Report("app-policy.json", require_complete_phase=True), harness=True,
          variants=(Variant("en", (), "English"),
                    Variant("de", (("ANGELO_APP_POLICY_QA_LANGUAGE", "de_DE"),), "German: the longest card text, every "
                            "check compares with what the app shows in German"),
                    Variant("ar", (("ANGELO_APP_POLICY_QA_LANGUAGE", "ar_EG"),), "Arabic: the card mirrors, every check "
                            "compares with what the app shows in Arabic"),
                    Variant("narrow", (), "A narrow 1024 x 700 window", (1024, 700)))),
    Suite("test_blender_personal_endpoints.py", GUI,
          "The person's own model server with no team: the section, the add sheet's Find models (nothing there, then "
          "a server) and Add server, Test connection's step while it runs, its tool and context checks against two "
          "local fake servers (one measured, one reporting a short window Ollama's way), the report's keyboard order, "
          "Arabic and a large UI scale, the row's one-line problem, the policy's lock in the section's place, Remove",
          Report("personal-endpoints.json", require_complete_phase=True), event_simulate=True,
          variants=(Variant("en", (), "The default window"),
                    Variant("narrow", (), "A narrow 1024 x 700 window", (1024, 700)))),
    Suite("test_blender_tool_text_notice_gui.py", GUI,
          "A reply that is only a tool call written as text: the turn's end adds one person-only amber card under it, "
          "kept from every model, drawn in English, Arabic and a narrow chat",
          Report("tool-text-notice-gui.json", require_complete_phase=True), event_simulate=True,
          default_chat=True, timeout=180, notes="No provider, account, network or inference."),
    Suite("test_blender_model_default_label_gui.py", GUI,
          "The composer's model chip names the runtime's own default entry itself (\"Provider default\", never the "
          "provider's \"Default (recommended)\"), translated and whole in English, German, Japanese and Arabic",
          Report("model-default-label-gui.json", require_complete_phase=True), event_simulate=True,
          default_chat=True, timeout=240, platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS,
          variants=(Variant("en", (), "The default window"),
                    Variant("narrow", (), "A narrow 1024 x 700 window", (1024, 700))),
          notes="The stand-in claude CLI (fake_provider_cli.py) lists the entry; no account or inference."),
    Suite("test_blender_team_account.py", GUI,
          "Team account: status-bar item and menu, agent usage report, AI Providers, managed policy",
          Report("team-account.json", require_complete_phase=True)),
    Suite("test_blender_select_through_gui.py", GUI,
          "Select Through: box, lasso and circle reach what X-ray reaches in edit mesh, the paint vertex mask and "
          "Particle Edit, clicks stay visible-only, a user key toggles it; header and angle screenshots",
          Report("select-through-gui.json", require_complete_phase=True), event_simulate=True),
    Suite("test_blender_walk_fly_confirm_gui.py", GUI,
          "Walk and Fly navigation (Shift+`): entering and confirming with Enter/Numpad Enter keeps the new "
          "eye position without jumping back toward the start, while Escape restores the start position",
          Report("walk-fly-confirm-gui.json", require_complete_phase=True), event_simulate=True),
    Suite("test_blender_select_through_director_gui.py", GUI,
          "Select Through in Director: Tab, a box, Z's shading pie to turn it on, the box reaching the hidden cube, "
          "Ctrl+Z / Ctrl+Shift+Z, the pie to turn it off; window events only",
          Report("select-through-director.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS,
          notes="Stand-in claude/codex CLIs (fake_provider_cli.py) answer start-up sign-in checks; no account or inference.",
          harness=True),
    Suite("test_blender_markup_director_gui.py", GUI,
          "Mark up a picture in Director: the + menu row opens the 3D view in the viewer; a pen stroke and an arrow, "
          "Undo and Redo, a comment pin with its note, typed instructions, Send to Angelo with both pictures",
          Report("markup-director.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          timeout=420, platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS,
          notes="Stand-in claude/codex CLIs (fake_provider_cli.py) answer start-up sign-in checks; no account or inference.",
          harness=True,
          variants=(Variant("en", (), "English"),
                    Variant("ar", (("ANGELO_MARKUP_QA_LANGUAGE", "ar_EG"),), "Arabic: the bars mirror, the picture never"),
                    Variant("narrow", (), "A narrow 1024 x 700 window", (1024, 700)))),
    Suite("test_blender_overlay_input_gui.py", GUI,
          "A drawn overlay takes every interaction inside it: the picture viewer's palette and bar padding draw no "
          "mark and the wheel there zooms nothing; the AI Providers page's open menu keeps Tab, the wheel and right "
          "presses from the page behind it; window events only",
          Report("overlay-input.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          timeout=420, platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS,
          notes="Stand-in claude/codex CLIs (fake_provider_cli.py) answer start-up sign-in checks; no account or inference.",
          harness=True,
          variants=(Variant("en", (), "English"),
                    Variant("ar", (("ANGELO_OVERLAY_QA_LANGUAGE", "ar_EG"),), "Arabic: both surfaces mirror"))),
    Suite("test_blender_uv_checker_director_gui.py", GUI,
          "Viewport UV checker in Director: F3 turns it on, the + menu's row opens its card, clicks choose patterns, "
          "repeats, objects and a named UV map, Edit Mode stays live, heavy-scene draw time off/on, F3 turns it off",
          Report("uv-checker-director.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          timeout=600, platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS,
          notes="Stand-in claude/codex CLIs (fake_provider_cli.py) answer start-up sign-in checks; no account or inference.",
          harness=True),
    Suite("test_blender_agent_ux_director_gui.py", GUI,
          "2.1.0 chat features in Director: + menu Rules (this project, all projects), an @ mention picked and sent, a "
          "script card's Always run this exact script (remembered, run, removed from Rules > Scripts), Folder as "
          "context through Blender's file browser, each of those grants refused to a script and to code with no "
          "press, the vetted folders refused even to the person, chat search finding a word of Angelo's reply",
          Report("agent-ux-director.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          timeout=480, platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS,
          notes="The stand-in claude CLI (fake_provider_cli.py) plays scripted rounds; no account, network or "
                "inference.", harness=True),
    Suite("test_blender_loops_menu.py", GUI,
          "Loops menu in Director: each item (Bridge, Circle, Curve, Flatten, Gstretch, Relax, Space) from the "
          "right-click menu by keyboard on a real loop changes it as that tool does; the Edge menu's Loops runs "
          "Relax; F3 'gstretch' runs Gstretch to Annotation",
          Report("loops-menu.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          timeout=600, platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS,
          notes="Stand-in claude/codex CLIs (fake_provider_cli.py) answer start-up sign-in checks; no account or inference.",
          harness=True),
    Suite("test_blender_splat_export_director_gui.py", GUI,
          "Export Splats in the confined app, Director: the person's export opens the save browser in the document's "
          "folder with one clean name whatever the object is called, Return writes it, nothing where the name pointed; "
          "an assistant script's path outside Angelo's folders, or an existing file of the person's, is refused with "
          "nothing written; the browser asks before replacing; a typed name keeps .ply",
          Report("splat-export-director.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          timeout=300, platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS,
          notes="Stand-in claude/codex CLIs (fake_provider_cli.py) answer start-up sign-in checks; no account or inference."),
    Suite("test_blender_retopology_director_gui.py", GUI,
          "Retopology in Director: the + menu's Model group lists it, its row without a mesh changes nothing, with a "
          "scan selected it opens the options and Return runs the job; an all-quad result near the face target with "
          "its facts, the scan unchanged; Ctrl+Z / Ctrl+Shift+Z",
          Report("retopology-director.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          timeout=420, platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS,
          notes="Stand-in claude/codex CLIs (fake_provider_cli.py) answer start-up sign-in checks; no account or inference.",
          harness=True),
    Suite("test_blender_voxel_remesh_guard_gui.py", GUI,
          "Voxel remesh guard dialogs from Sculpt Mode: refusal (Return cancels), large (Escape keeps, Return "
          "remeshes), fitting (no dialog); screenshots",
          Report("voxel-remesh-guard-gui.json", require_complete_phase=True), event_simulate=True, timeout=600),
    Suite("test_blender_face_rig_gui.py", GUI,
          "Face Expressions card in Director: the + menu's row opens it, Find landmarks lists each marker (those to "
          "check first), a row selects and frames its marker, Find again asks after a marker moved, Make "
          "expressions writes 52 keys on the face and its eyeball objects with every check passed, Make again "
          "follows a moved marker, Add controls drives them, Live waits with Record off and Copy, close",
          Report("face-rig-gui.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          timeout=300, serial=True, notes="Its variants share a fixed local UDP port (11111): one at a time. No provider or account.",
          variants=(Variant("en", (), "English, with the 4x scale step"),
                    Variant("de", (("ANGELO_FACE_QA_LANGUAGE", "de_DE"),), "German: the longest labels"),
                    Variant("ar", (("ANGELO_FACE_QA_LANGUAGE", "ar_EG"),), "Arabic: the card mirrors"),
                    Variant("w1024", (), "A 1024 x 700 window", (1024, 700)),
                    Variant("de_w1024", (("ANGELO_FACE_QA_LANGUAGE", "de_DE"),), "German in a 1024 x 700 window",
                            (1024, 700)),
                    Variant("ar_w1024", (("ANGELO_FACE_QA_LANGUAGE", "ar_EG"),), "Arabic in a 1024 x 700 window",
                            (1024, 700)))),
    Suite("test_blender_engine_skeleton_gui.py", GUI,
          "Rig check card in Director: the + menu's row opens it, clicks switch Unreal, Unity and Godot and the file "
          "format, open More problems, Notes and Details, Copy Report, Check Again after a fix, close",
          Report("engine-skeleton-gui.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          timeout=300, platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS,
          notes="Stand-in claude/codex CLIs (fake_provider_cli.py) answer start-up sign-in checks; no account or inference.",
          harness=True),
    Suite("test_blender_rig_auto_markers_gui.py", GUI,
          "Rig from Markers' marker modal in Director: opens front orthographic with every marker, Esc changes nothing, "
          "hover shows a label, a drag moves a marker and its mirror, M turns mirroring off, F frames a hand and a "
          "fingertip ring dragged sets it, Enter builds the Rigify rig at the dragged markers and restores the view",
          Report("rig-auto-markers-gui.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          timeout=600, platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS,
          notes="Stand-in claude/codex CLIs (fake_provider_cli.py) answer start-up sign-in checks; no account or inference.",
          harness=True,
          variants=(Variant("en", (), "English"),
                    Variant("ar", (("ANGELO_RIG_MARKERS_QA_LANGUAGE", "ar_EG"),), "Arabic: labels and hints right to left"),
                    Variant("ja", (("ANGELO_RIG_MARKERS_QA_LANGUAGE", "ja_JP"),), "Japanese: the hint's width wraps"),
                    Variant("narrow", (), "A narrow 1024 x 700 window", (1024, 700)))),
    Suite("test_blender_rig_auto_markers_life_gui.py", GUI,
          "Rig from Markers' marker modal ends with its file and its view in Director: the hint says where the keys "
          "work while the pointer is over the chat; New File and a closed view each end the markers, and they open "
          "again after (never \"already open\")",
          Report("rig-auto-markers-life-gui.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          timeout=480, platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS,
          notes="Stand-in claude/codex CLIs (fake_provider_cli.py) answer start-up sign-in checks; no account or inference.",
          harness=True),
    Suite("test_blender_clip_export_director_gui.py", GUI,
          "Export Action Clips in the confined app, Director, before and after a script region: the browser opens in "
          "the document's folder with one clean name whatever the armature is called; a clip file of the person's is "
          "listed in it and replaced only with Replace ticked in that run; after a cancel no script writes the picked "
          "file, nor a path outside Angelo's folders, nor over the person's clip",
          Report("clip-export-director.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          timeout=300, platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS,
          notes="Stand-in claude/codex CLIs (fake_provider_cli.py) answer start-up sign-in checks; no account or inference."),
    Suite("test_blender_branding.py", GUI, "Native menu/logo branding",
          Report("branding.json", require_complete_phase=True)),
    Suite("test_blender_window_chrome.py", GUI,
          "Angelo's teal on the top bar and the OS title bar: theme, pixels, menu text contrast, other windows and themes",
          Report("window-chrome.json", require_complete_phase=True),
          notes="The title-bar colour and text appearance are read from AppKit on macOS only; the theme and pixel "
                "checks run everywhere. Opens two more windows at the end."),
    Suite("test_blender_camera_light_programs.py", BACKGROUND, "Camera/light programs, revisions, Undo and stale gates",
          Report("camera-light-programs.json")),
    Suite("test_blender_review_light_rig.py", BACKGROUND,
          "Review of orbit placement through the real controller: one resolution, camera dependencies, far orbits",
          Report("review-light-rig.json"),
          notes="Adversarial reproductions; fails while a recorded fault reproduces. No provider or network.",
          harness=True),
    Suite("test_blender_engine_fix_gui.py", GUI,
          "The engine fix in a window: its approval card (three fixes for Unity, a frame-range one among them), the "
          "Approve click, one Ctrl+Z restoring every fix, redo",
          Report("engine-fix-gui.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS,
          notes="Stand-in claude CLI (fake_provider_cli.py); no account, network or inference."),
    Suite("test_blender_stopped_request_notice.py", GUI,
          "A request the host stopped ends with the kit's notice: nothing changed (amber) or earlier changes kept (coral)",
          Report("stopped-request-notice.json", require_complete_phase=True), event_simulate=True, default_chat=True),
    Suite("test_blender_engine_export_gui.py", GUI,
          "The engine export in a window: the agent's card, Approve, the file in the workspace and the scene "
          "unchanged; File > Export > Game Engine and its report card; the + menu's Inspect row",
          Report("engine-export-gui.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS,
          notes="Stand-in claude CLI (fake_provider_cli.py); no account, network or inference."),
    Suite("test_blender_fbx_e2e_gui.py", GUI,
          "Folder-scoped binary and ASCII FBX imports, approved Unity and web exports after a confined script, "
          "successful Unity and background GLB read-back, and FBX replacement by the export operator with a "
          "one-call vouch",
          Report("fbx-e2e-gui.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          extra_args=("--offline-mode",), platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS,
          notes="Stand-in claude CLI (fake_provider_cli.py); no account, network or inference."),
    Suite("test_blender_chat_cards.py", GUI, "Plain approval cards, limit/offline notices, voice visibility and snapshot text",
          Report("chat-cards.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS,
          notes="Stand-in claude/codex CLIs (fake_provider_cli.py) answer a turn with a limit result; no account or inference."),
    Suite("test_blender_download_card.py", GUI,
          "angelo_download's card in Ask and in Auto (host, link, size cap, folder), a real Approve, the file in "
          "assets/downloads, cloud metadata and a page refused with no file",
          Report("download-card-gui.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS,
          notes="Stand-in claude CLI (fake_provider_cli.py); steps requested as a provider's MCP call requests them; "
                "a stand-in network for download_fetch only; no account, network or inference.", harness=True),
    Suite("test_blender_attachment_file_gui.py", GUI,
          "Ask and Auto attachment delivery, a real approval from a secondary window, private copies, "
          "dirty-state Undo and Redo, held folder delivery, Team Library revocation and request checkpoint recovery",
          Report("attachment-file-gui.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS,
          notes="Stand-in claude CLI (fake_provider_cli.py); steps requested as a provider's call requests them; the "
                "app's own script confinement; no account, network or inference. Set "
                "ANGELO_QA_REQUIRE_ONE_FILE_ENCODE_FAILURE=1 for the WITH_GTESTS native fault proof, including six "
                "terminal receipts and five fresh requests through the stand-in.",
          options_env=("ANGELO_QA_REQUIRE_ONE_FILE_ENCODE_FAILURE",), harness=True),
    Suite("test_blender_approval_wait.py", GUI,
          "Waiting for approval is the card: Auto's why-line, nothing says it waits after decline, expiry or approve, "
          "the pill and its double-click shield",
          Report("approval-wait-gui.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS,
          notes="Stand-in claude CLI (fake_provider_cli.py) for the connection; steps requested as a provider's MCP "
                "call requests them; the app's own tool pump; no account, network or inference.", harness=True),
    Suite("test_blender_approval_title.py", GUI,
          "An approval card's long title is its header whole, never a body row; a chat opened at a tall card shows "
          "its top (2.2.0 audit MW-6), in English, German and Arabic",
          Report("approval-title-gui.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS,
          notes="Stand-in claude CLI (fake_provider_cli.py) for the connection; a script step requested as a "
                "provider's MCP call requests it; no account, network or inference.",
          variants=(Variant("window", (), "The machine's own window"),
                    Variant("narrow", (), "A 1024 x 700 window", (1024, 700)))),
    Suite("test_blender_covered_approve.py", GUI,
          "A menu over a chat card's armed Approve: a double-click whose first press is on the menu's item grants "
          "nothing (the guard's consent region takes no move or press under a popup and starts again when it goes); "
          "the person's own move and click then approves",
          Report("covered-approve-gui.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS,
          notes="Stand-in claude CLI (fake_provider_cli.py) for the connection; a step requested as a provider's MCP "
                "call requests it; the app's own tool pump; no account, network or inference."),
    Suite("test_blender_codex_turn_errors.py", GUI,
          "A Codex turn a throttle or usage limit ends: its notice card at once, one automatic resend, an idle chat",
          Report("codex-turn-errors.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS, timeout=240,
          notes="The stand-in codex app-server (fake_provider_cli.py) ends scripted turns as codex 0.162 does "
                "(HTTP 429, usage limit); no account, network or inference."),
    Suite("test_blender_chat_overlays_gui.py", GUI,
          "What the chat draws over its own controls takes every interaction inside it: the @ list over the Changes "
          "pill and the blocked-tool notice over the pills leave no hit or C consent region beneath them; real window "
          "presses, hover and wheel on them reach nothing beneath; a reveal shield takes a press first as before; a "
          "thumb drag to either end of a paged history loads that end; left "
          "to right, at a 0.7 interface scale and Arabic right to left",
          Report("chat-overlays.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          notes="Transcript rows, the @ list, a blocked click and a reveal shield set directly; no provider, "
                "account or network."),
    Suite("test_blender_chat_replies.py", GUI,
          "Markdown replies, a streaming fence, a media tile, notice cards, the transcript scrollbar, Arabic, narrow, scale, "
          "shipped Arabic labels and clipboard on narrow preview, sculpt and delegated summaries, and authored "
          "controls through Details and a bidirectional soft-wrap drag with precise highlight geometry",
          Report("chat-replies.json", require_complete_phase=True,
                 required_checks=("arabic_preview-summary_paints_the_shipped_label",
                                  "arabic_preview-literal_paints_the_shipped_label",
                                  "arabic_delegate-summary_paints_the_shipped_label",
                                  "arabic_delegate-short_paints_the_shipped_label",
                                  "arabic_delegate-literal_paints_the_shipped_label",
                                  "arabic_sculpt-region_paints_the_shipped_label",
                                  "arabic_sculpt-resolution_paints_the_shipped_label",
                                  "scaled_opposing-controls-soft-wrap-forward_copies_the_highlighted_text",
                                  "scaled_opposing-controls-soft-wrap-reverse_copies_the_highlighted_text",
                                  "scaled_opposing-controls-soft-wrap-forward_highlights_only_the_glyphs",
                                  "scaled_opposing-controls-soft-wrap-reverse_highlights_only_the_glyphs")),
          event_simulate=True, default_chat=True,
          notes="Transcript rows and card inputs supplied by the fixture; no provider, account or network."),
    Suite("test_blender_steering.py", GUI,
          "Messages sent while a Claude turn runs: a steer read at the next round, three queued (removed, edited, "
          "switched) sent as one request, a model chosen meanwhile taking over after the turn, Stop pausing until Send",
          Report("steering.json", require_complete_phase=True), timeout=480, event_simulate=True, default_chat=True,
          platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS,
          notes="The stand-in claude CLI (fake_provider_cli.py) plays scripted, held rounds; no account, network or "
                "inference.", harness=True),
    Suite("test_blender_steering_codex.py", GUI,
          "Steering a Codex turn: a native turn/steer when no call is outstanding, read before the reply naming it; "
          "a steer waits while an approval holds the step and approves nothing",
          Report("steering-codex.json", require_complete_phase=True), timeout=420, event_simulate=True,
          default_chat=True,
          platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS,
          notes="The stand-in codex app-server (fake_provider_cli.py) holds its call turns and keeps turn/steer; "
                "no account, network or inference."),
    Suite("test_blender_chat_history.py", GUI,
          "10,000 activities: wheel through grouped/withdrawn pages to first/latest, append and resize",
          Report("chat-history.json", require_complete_phase=True), timeout=420, event_simulate=True,
          default_chat=True, notes="Synthetic transcript only; no provider/account/network."),
    Suite("test_blender_chat_scroll_caret.py", GUI,
          "A trackpad swipe moves the transcript as Blender's Outliner; caret, click and typing land on the drawn "
          "glyphs (wrapped, accented, Japanese, emoji) at three Resolution Scales",
          Report("chat-scroll-caret.json", require_complete_phase=True), timeout=420, event_simulate=True,
          default_chat=True, notes="Transcript rows set directly; no provider, account or network."),
    Suite("test_blender_composer_gui.py", GUI,
          "A long draft scrolls in the composer (wheel, trackpad, scrollbar, click, typing, drag-select, paste; 1x, "
          "1.5x, Arabic) and never the transcript; every text-field key of this platform's table, double and "
          "triple clicks, the draft's own Undo, and the keys after a keyconfig preset reload",
          Report("composer-gui.json", require_complete_phase=True), timeout=600, event_simulate=True,
          default_chat=True, notes="Transcript rows set directly; no provider, account or network."),
    Suite("test_blender_composer_ime_gui.py", GUI,
          "An input method types into the composer: the session and candidate window at the drawn caret, the "
          "composition inline over the selection, its keys never editing the draft, the commit with one Undo, and "
          "the session through the pointer leaving, a menu and Escape",
          Report("composer-ime-gui.json", require_complete_phase=True), timeout=300, event_simulate=True,
          default_chat=True, platforms=("darwin", "win32"),
          platform_reason="Blender's input method support (WM_CAPABILITY_INPUT_IME) is macOS and Windows; "
                          "X11 has none.",
          notes="Compositions through Window.ime_simulate (WM_event_IME_apply); no provider, account or network."),
    Suite("test_blender_confinement_attacks.py", BACKGROUND,
          "Every confinement attack (aliases, private paths, programs, native code, the network, unhooking, work "
          "left for later) against the C confinement in the app; the guard module exposes no state or settable "
          "attribute", Report("confinement-attacks.json"), timeout=300),
    Suite("test_blender_chat_workspace.py", BACKGROUND,
          "Chats stay apart with the C confinement: two chats, an outside app's conversation and a worker's chat on "
          "one state folder; each one's scripts and file tools reach only its own folder, which goes with it",
          Report("chat-workspace.json"), timeout=300),
    Suite("test_blender_chat_folder_attacks.py", BACKGROUND,
          "One chat's code never opens another chat's folder: another chat's finalizer, dunder and operator, work put "
          "into its live thread, a path its script set and the person saves later, a deleted chat's leftovers",
          Report("chat-folder-attacks.json"), timeout=300,
          notes="Also checks texture retention after Save, Save Copy and a confined Save."),
    Suite("test_blender_chat_folder_writers.py", BACKGROUND,
          "Cross-chat writes on shared data, two-call render path restoration, File Output templates, and RNA "
          "point-cache updates before and after saving", Report("chat-folder-writers.json"), needs_opengl=True,
          notes="Covers reused instances, human relinks, and held-out writers. No fluid cases without Mantaflow."),
    Suite("test_blender_chat_writer_set_cost.py", BACKGROUND,
          "MeshVertex.co, render.filepath and render.resolution_x sets with and without an agent script region",
          Report("chat-writer-set-cost.json"), timeout=180,
          notes="Compare ns/set on matching before and after binaries. There is no timing pass threshold."),
    Suite("test_blender_confinement_subinterpreter.py", BACKGROUND,
          "A sub-interpreter makes every confinement hot path ask for good: unconfined, importing _interpreters sets "
          "it (create() raises no event of its own), create() and code run there keep it, and a script still runs",
          Report("confinement-subinterpreter.json"), timeout=120,
          variants=(Variant("import", (("ANGELO_SUBINTERP_ROUTE", "import"),), "Unconfined import of _interpreters"),
                    Variant("alias", (("ANGELO_SUBINTERP_ROUTE", "alias"),),
                            "Unconfined _imp creation of _interpreters as x._interpreters"),
                    Variant("builtin_direct", (("ANGELO_SUBINTERP_ROUTE", "builtin_direct"),),
                            "Unconfined _imp creation of _interpreters under its own name, no import"),
                    Variant("confined_alias", (("ANGELO_SUBINTERP_ROUTE", "confined_alias"),),
                            "A confined script makes x._lsprof and x._interpreters: both refused")),
          notes="One process per variant: the 'always' state can't be turned off, so no other suite shares it."),
    Suite("test_blender_confinement_escapes.py", BACKGROUND,
          "Nothing a script leaves behind runs unconfined (every trigger x carrier: destructors, the read-back, "
          "finalizers, weak-reference and gc callbacks, class attributes, module names and registries, held "
          "objects); class attributes and forged definitions are put back; SQLite, load-time texts and held "
          "descriptors leak nothing; ordinary code still runs", Report("confinement-escapes.json"), timeout=300),
    Suite("test_blender_child_start.py", BACKGROUND,
          "After an agent script, another Angelo starts as the executable C checked (every command builder), "
          "a real child runs with the package's library folder first and the launcher's preload on Linux, and a "
          "script cannot write beside the executable (the person's next launch)", Report("child-start.json"),
          timeout=300),
    Suite("test_blender_confinement_writers.py", BACKGROUND,
          "Blender's writers judged by the data their paths are built from: a script's output path, view suffix, "
          "material or cache name, File Output folder, image or text file, or a project it wrote and appended never "
          "makes a render, bake, save or unpack write over the person's file; a person's render or bake of their own "
          "data writes everything while scripts run", Report("confinement-writers.json"), timeout=900,
          needs_opengl=True),   # It renders and composites: a GPU path may be taken (Windows build4 has no GPU).
    Suite("test_blender_struct_lifetime.py", BACKGROUND,
          "Operator, Space and Modifier session numbers: never 0, kept by their struct, new for a struct made at a "
          "freed one's address, runtime-only (saves unchanged, a file read renumbers); a program fingerprint refuses "
          "a property with a Python getter instead of calling it",
          marker="ANGELO_STRUCT_LIFETIME_OK", timeout=180),
    Suite("test_blender_struct_lifetime_gui.py", GUI,
          "A collection importer's retained operator and the Properties, Preferences and sidebar search copies expire "
          "at teardown; live wrappers stay readable and successive allocations have fresh session numbers",
          Report("struct-lifetime-gui.json", require_complete_phase=True), timeout=180),
    Suite("test_blender_runtime_fingerprints.py", BACKGROUND,
          "Stored runtime RNA native coverage, timing and guarded-walk equivalence on objects and materials",
          Report("runtime-fingerprints.json", require_complete_phase=True), timeout=300,
          options_env=("ANGELO_QA_ADDRESS_BASELINE",)),
    Suite("test_blender_worker_merge_ownership.py", BACKGROUND,
          "A depsgraph handler's data reassignment makes a merge refuse and preserve the handler's allocation",
          Report("worker-merge-ownership.json"), timeout=180),
    Suite("test_blender_fixed_folders.py", BACKGROUND,
          "Every fixed folder (fixed_folders: Media Studio's library, updates, the CLI socket folder, the online "
          "Essentials cache, an unsaved document's downloads) is named at startup, kept when a script unvouches it, "
          "and written by Angelo's own writers after a script ran; a folder nobody named stays refused",
          Report("fixed-folders.json"), timeout=300, needs_opengl=True,
          notes="C answers yes to every path until a script region begins, so a folder never registered fails only "
                "after one: the suite runs a script first.",
          variants=(Variant("beside_store", (("ANGELO_FIXED_FOLDERS_CASE", "beside_store"),),
                            "The account store named, no library: the library beside it, outside every private folder"),
                    Variant("named", (("ANGELO_FIXED_FOLDERS_CASE", "named"),), "The library named by the environment"),
                    Variant("default", (("ANGELO_FIXED_FOLDERS_CASE", "default"),),
                            "Neither named: the per-user data folder of the isolated test profile"))),
    Suite("test_blender_guard_diag.py", BACKGROUND,
          "A diagnostic build without the agent-script confinement (the guard's cost-bisect switch) refuses every "
          "agent script with a text that says why; any other build runs an admitted one",
          marker="ANGELO_GUARD_DIAG_OK", timeout=120),
    Suite("test_blender_confinement_pipeline.py", BACKGROUND,
          "Pipeline libraries (USD, OpenImageIO, OpenEXR, OpenVDB, MaterialX, OpenColorIO, OpenTimelineIO, OSL "
          "queries, Audaspace, Mantaflow) work on a confined script's own files; a private path named directly is "
          "refused, one reached through composition, XIncludes, LUT search paths or packaging is never read; USD's "
          "resolver is the confined one; every file entry point is classified",
          Report("confinement-pipeline.json"), timeout=420),
    Suite("test_blender_native_access.py", BACKGROUND,
          "ctypes is closed to confined scripts in place (every _ctypes module, one made later included) while "
          "Angelo's own ctypes work outside a script keeps working; a confined script's numpy, ctypes type "
          "descriptions, Cycles render and sound factory still work (Blender data passed as objects)",
          Report("native-access.json"), timeout=300,
          needs_opengl=True),   # Its Hydra Storm render draws on the GPU (refused on GPU-less build5, R3).
    Suite("test_blender_confinement_usd_unconfined.py", BACKGROUND,
          "When USD's resolver is not the confined one, a confined script reaches no USD (pxr modules Angelo "
          "loaded, Blender's USD operators, cache files, Hydra) while Angelo's own USD works; another primary "
          "resolver plugin in the environment never displaces the confined one",
          Report("confinement-usd-unconfined.json"), timeout=420,
          needs_opengl=True,   # closed_stock_hydra_render renders with Hydra Storm on the GPU (build5, R3).
          variants=(Variant("no_plugin_resolver", (("PXR_AR_DISABLE_PLUGIN_RESOLVER", "1"),),
                            "USD keeps its default resolver, as when the confined resolver's plugin is missing"),)),
    Suite("test_blender_script_confinement.py", BACKGROUND,
          "Agent-script confinement in the app: operators that open programs, install code, save preferences, "
          "grant or write private or startup files are refused; timers, draw handlers, handlers, driver functions "
          "and load-time texts a script leaves are confined; Angelo keeps its access; cost measured",
          Report("script-confinement.json"), timeout=300,
          timing_headroom=TimingHeadroom(5.0, 0.0546, 0.0784, "move_pool_copy_then_rename_s", "s"),
          # Its Strict cases turn Strict script protection off again as the person (confinement_link_cases).
          harness=True,
          # Both bytecode layouts: which .pyc a loader names, and which of it is installed code, differ
          # (confinement_loader_cases; break-it-confine-reparse SHOULD-4/5).
          variants=(Variant("pycache_prefix", (), "the app's bytecode cache prefix, as a release runs"),
                    Variant("no_pycache_prefix", (("PYTHONPYCACHEPREFIX", "off"),),
                            "no prefix (a relative one turns it off): bytecode beside each source, never written"))),
    Suite("test_blender_runtime_symlink.py", BACKGROUND,
          "A CLI runtime reached through a symbolic link (an installer's ~/.local/bin/claude -> versions/X), on PATH or "
          "as the Preferences pick, still starts after an agent script ran; a link retargeted later is refused; a "
          "refused start says so, never \"too old\"",
          Report("runtime-symlink.json"), timeout=120, notes="Stand-in CLIs; no provider, account or network."),
    Suite("test_blender_confined_classes.py", GUI,
          "Interface classes a confined script registered keep working after it ended: its operator runs (execute, "
          "poll), its panel and list are drawn, its menu opens, the panel re-registers and a class it only defined "
          "registers later, all confined; a panel instance's __del__ unregistering its class during the read-only "
          "draw is refused",
          Report("confined-classes.json", require_complete_phase=True), timeout=180,
          notes="2.2.0 lane c-handler-220 (agent-made operators and panels after the script). No provider, account "
                "or network."),
    Suite("test_blender_chat_approval_gate.py", GUI,
          "A Fab approval card in a short chat offers Approve only while its acquisition note is whole on screen: "
          "swept over interface scales and scroll positions against the glyphs really drawn, a click on the drawn "
          "button and Return on a focused Approve approve nothing while the note is partly scrolled away, and the "
          "card says to scroll; left to right and Arabic",
          Report("chat-approval-gate.json", require_complete_phase=True), timeout=720, event_simulate=True,
          default_chat=True, platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS,
          notes="2.2.0 Codex review of c20323b5aa7, MUST 3. No provider, account or network: the review facts and "
                "the approval are stand-ins."),
    Suite("test_blender_card_scene_resolver.py", GUI,
          "Every card launcher run by a script under a scene override in a window showing another scene: targets "
          "resolved in the override's scene alone (with and without an area), nothing in the window's scene changed, "
          "every card bound to the override's scene; launchers that change the window's views refuse",
          Report("card-scene-resolver.json", require_complete_phase=True), timeout=300, harness=True,
          notes="W-20 (card_scene.resolve). Cards are recorded as asked for, never shown; no provider, account or "
                "network. The harness scope stands in for the person's click on guarded launchers (AI Render)."),
    Suite("test_blender_timer_returns.py", GUI,
          "In Blender's own event loop: Angelo timer callbacks returning False, True, a negative delay or a tuple "
          "run once and end; delays run until None; another module's False keeps running (Blender's rule); a "
          "callable registered twice holds two timers; partials and bound methods count as their function's module",
          Report("timer-returns.json", require_complete_phase=True), timeout=120,
          notes="2.3.0 timer falsy-loop fix (native check in bpy_app_timers.cc). No provider, account or network."),
    Suite("test_blender_card_scene_timers.py", GUI,
          "Two windows showing two scenes: cards asked for from a timer (a region render's end, an AI render's "
          "result, a background notice) belong to their own request's scene, never the timer's first window; closing "
          "a window that holds a card closes it at once and the next card shows",
          Report("card-scene-timers.json", require_complete_phase=True), timeout=180,
          notes="2.2.0 audit P1-1/P1-2/P2 (card scene binding). No provider, account or network: the AI render's "
                "run is a stand-in that has ended."),
    Suite("test_blender_class_call_refs.py", GUI,
          "A class call Blender rejects (a panel draw that no longer takes a draw's arguments, or is no longer a "
          "function) frees the instance it made, for an ordinary add-on's panel and an agent script's alike, and the "
          "instance's __del__ can't unregister the class during that call",
          Report("class-call-refs.json", require_complete_phase=True), timeout=180,
          notes="2.2.0 audit P2 (rejected-call references). No provider, account or network."),
    Suite("test_blender_confined_timers.py", GUI,
          "Timers a confined script registered fire confined in the running app and are found by their own "
          "functions: one unregisters itself while it runs (Blender holds its callable through the call), one "
          "re-arms and stops by returning None",
          Report("confined-timers.json", require_complete_phase=True), timeout=120,
          notes="2.2.0 cut blocker lane c-handler-220 (timers keyed by the function the trampoline runs). No "
                "provider, account or network."),
    Suite("test_blender_confined_callback_errors.py", BACKGROUND,
          "A confined script's property callbacks (update, get, set) that raise or return a wrong value after the "
          "script ended are reported and the app keeps running (the report reads no function fields of the "
          "confinement's trampoline)",
          Report("confined-callback-errors.json"), timeout=180,
          notes="2.2.0 lane c-handler-220. No provider, account or network."),
    Suite("test_blender_update_confined.py", BACKGROUND,
          "The self-update's files against a confined script: an offer whose version a script changed in place to "
          "name Angelo's state removes nothing when withdrawn, a script writes nothing in the updates folder, and "
          "Angelo still writes in a version's folder",
          Report("update-confined.json"), timeout=300, notes="No provider, account or network."),
    Suite("test_blender_strict_script_protection.py", BACKGROUND,
          "Strict script protection: off by default, C's flag follows the preference, every confined route to it "
          "(attribute, property_unset, ID properties, its definition, the C setter and sync, Angelo's sync) changes "
          "nothing, the run-end sweep puts a reset back, off takes the person (harness child), a preference read "
          "brings the flag along, and a worker takes the lead's value",
          Report("strict-protection.json"), timeout=600, notes="Three child Angelos; no provider, account or network.",
          harness=True),
    Suite("test_blender_strict_person_click.py", GUI,
          "Strict script protection turned off by the person's real press, on its AI Providers switch and on its own "
          "checkbox: preference, C's flag, the confinement's reader, the saved choice, the page's switch and os.stat "
          "all say off, with no refusal; Angelo's own code without a press can't",
          Report("strict-person-click.json"), event_simulate=True, timeout=240,
          notes="The person's path itself (build3 on 1f95324). No provider, account or network."),
    Suite("test_blender_trusted_scripts.py", GUI,
          "Trusted scripts: exact review runs once, chat consent runs automatically, revoked or Read-only never runs",
          Report("trusted-scripts.json", require_complete_phase=True), timeout=120,
          notes="A stand-in conversation through the real admission, approval operator, executor and snapshots; "
                "no provider or account.", harness=True),
    Suite("test_blender_trusted_scripts_consent.py", GUI,
          "The trusted-scripts consent dialog opened by a real click on the Approval Policy menu's item (a script's "
          "invoke refused; default off, Escape cancels, Enter grants, the item again revokes), then a hosted worker "
          "chat's approval cards approved, declined and stale in the window",
          Report("trusted-consent-gui.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          timeout=120, serial=True,
          notes="A real pointer press on the menu item (its C ticket) and synthetic keys on the real dialog, then "
                "(hosted variant) a worker chat's cards clicked in the "
                "window: a typed edit approved runs in the worker, a script's card is shown and declined so it never "
                "runs, a stale card is refused. The stand-in codex (hosted_codex_stand_in.py) plays the model; no "
                "account or inference. The lanes variant records the hosted cases skipped.",
          variants=WORKER_CHAT_HOST, harness=True),
    Suite("test_blender_forget_changes_reach.py", GUI,
          "Forget Agent Changes in a Folder from the + menu (Apps and settings) and the AI Providers page (Agent "
          "permissions) by the person's presses: each opens the folder browser and Return forgets the folder; a "
          "script's call refused first",
          Report("forget-changes-reach.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          timeout=240, serial=True,
          notes="2.1.0 (coordinator's ruling of 2026-11-17). Captures forget-*.png for review. No provider, account "
                "or network."),
    Suite("test_blender_grant_surfaces.py", GUI,
          "Grants by the person's real presses, end to end: Auto from the composer's popover, a script's Review, a "
          "connection's key saved in the AI Providers sheet; each refused first from a script",
          Report("grant-surfaces.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          timeout=240, serial=True,
          notes="The coordinator's 2.0.0 condition: suites testing these forms stand in for the person through the "
                "harness, so this one covers the real path (C's press tickets). No provider, account or network."),
    Suite("test_blender_writers_typed_gui.py", GUI,
          "A folder the person typed for one writer is that writer's only: typed into a File Output node's folder "
          "field, it lets that node's files be written after a script tagged the node, and never a render a script "
          "pointed into it", Report("writers-typed.json", require_complete_phase=True), event_simulate=True,
          timeout=300, serial=True,
          notes="Piece 10's re-read of f9f24cc6ffd, MUST-C: typed records need the interface. Cycles on the CPU, a "
                "CPU composite; no provider, account or network."),
    Suite("test_blender_button_arming.py", GUI,
          "Blender's own buttons arm for a grant only while the person's move put the pointer on them where they are "
          "drawn now: armed by a real move, disarmed by leaving and by a scroll that moves them on screen",
          Report("button-arming.json", require_complete_phase=True), event_simulate=True, timeout=150, serial=True,
          notes="The reviewer's read of 6392a6f (its SHOULD): a button in the Preferences window, read through "
                "_angelo_jobs.button_arming. No provider, account or network."),
    Suite("test_blender_pointer_warp.py", GUI,
          "Code never aims the person's click: a press where code warped the pointer grants nothing until the person "
          "moves out and back in. The guard also denies a script's pointer, menu and native tooltip functions",
          Report("pointer-warp.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          timeout=180, serial=True,
          notes="The independent review of 9c8b4e57077 (its MUST): the composer's approval popover's Approve for me "
                "row, opened by the person's press. No provider, account or network."),
    Suite("test_blender_light_rig_local_collections.py", GUI,
          "Light Rig's rollback with a 3D View's Local Collections on: a Spot rig that fails making its second light "
          "puts the key back in its collection with its eye, each view layer's selection and the active object kept",
          Report("light-rig-local-collections.json", require_complete_phase=True), timeout=180,
          notes="Reviews 25 and 26 of the 2.2.0 ownership audit: Local Collections drop a Base on unlink, which a background "
                "build cannot reach. No render, provider, account or network."),
    Suite("test_blender_status_bar_buttons.py", GUI,
          "A GUI proof finds a button the status bar draws (a window's global area, no screen's): the waiting app's "
          "notice is listed with its place in the bottom bar",
          Report("status-bar-buttons.json", require_complete_phase=True), event_simulate=True, timeout=120,
          notes="The 2.0.1 candidate proofs: every status-bar notice proof had fallen back to opening the chat. No "
                "provider, account or network."),
    Suite("test_blender_fast_press.py", GUI,
          "A press before a grant control armed does nothing, quietly: the control shows a hint, no error shows, and "
          "a small move inside it then a press grants; on the chat canvas and on Blender's own menu item",
          Report("fast-press.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          timeout=180, serial=True,
          notes="The coordinator's ruling on the 0.3 s arm (2026-11-16): the approval popover's Approve for me row and "
                "the Approval Policy menu's Trust scripts item. No provider, account or network."),
    Suite("test_blender_turn_recovery.py", GUI,
          "Failed plan steps: a long round, failed lookups, a rolled-back commit, a script that raises and its Undo steps",
          Report("turn-recovery.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS, timeout=480,
          notes="The stand-in claude CLI (fake_provider_cli.py) plays rounds the suite scripts; no account or inference."),
    Suite("test_blender_reply_stream.py", GUI,
          "A streamed Claude plan reply in the chat: grows as written; refused, stopped or withdrawn leaves no row; no key",
          Report("reply-stream.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS, timeout=300,
          notes="The stand-in claude CLI (fake_provider_cli.py) streams plans as fine-grained tool input; "
                "imports the add-on from the checkout; no account or inference."),
    Suite("test_blender_plan_progress.py", GUI,
          "A plan's provisional steps in the live row: drawn as it is written, labelled Planned; refused, stopped "
          "or keyed leaves nothing; Arabic",
          Report("plan-progress.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS, timeout=300,
          notes="The stand-in claude CLI (fake_provider_cli.py) streams the timed plan at Opus 5.5's recorded pace "
                "and holds every other plan fragment by fragment until the suite has seen it; imports the add-on "
                "from the checkout; no account or inference."),
    Suite("test_blender_script_stream.py", GUI,
          "A script being written under the live row: its newest lines and count as written; refused or stopped "
          "leaves nothing; no key; the main thread keeps ticking",
          Report("script-stream.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS, timeout=300,
          options_env=("ANGELO_SCRIPT_STREAM_TIMING",),
          notes="The stand-in claude CLI (fake_provider_cli.py) streams a script plan at Opus 5.5's recorded pace; "
                "imports the add-on from the checkout; no account, inference or script run."),
    Suite("test_blender_hidden_wait.py", GUI,
          "Hidden approval launcher and other-chat pointer, exact request reveals and opening input shields",
          Report("hidden-wait.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          timeout=120, serial=True,
          notes="Synthetic pending production ToolCalls, no tool queue or provider; actual window events and "
                "screenshots plus separately tagged native placement contracts. Independent pixel review required."),
    Suite("test_blender_chat_waiting.py", GUI,
          "The chat's marble wait: carved while Claude plans, tapped by real progress, revealed when the plan "
          "arrives; frames capped and stopped with the turn; Reduce Motion; draw cost and pixels",
          Report("chat-waiting.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS, timeout=300, serial=True,
          options_env=("ANGELO_QA_WAIT_EXTRA_SHARE",),   # The loop-rate check's positive control; never in a round.
          notes="The stand-in claude CLI (fake_provider_cli.py) streams thinking lines and a castle plan at "
                "Opus 5.5's recorded pace, held at each moment the suite observes until it has seen it "
                "(fake_provider_cli.hold); imports the add-on from the checkout; no account or inference."),
    Suite("test_blender_everyday_turns.py", GUI,
          "Whole turns with batch, also, Subdivision, a sky and Cycles: built, edited again, verified and undone",
          Report("everyday-turns.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS, timeout=480,
          notes="The stand-in claude CLI (fake_provider_cli.py) plays rounds the suite scripts; no account or inference."),
    Suite("test_blender_guard_tickets.py", GUI, "Grant tickets only from an aimed press on a region Angelo "
          "registered: never within the shield, from keys or keymap items, on overlapping or vanished regions",
          Report("guard-tickets.json"), event_simulate=True),
    Suite("test_blender_guard_overlap.py", GUI, "A consent control under the 3D view's open N panel takes none of "
          "the person's input there; its transparent part passes it on; hiding it restarts what it covered",
          Report("guard-overlap.json"), event_simulate=True),
    Suite("test_blender_chat_hit_testing.py", GUI, "Scissored approval/preview controls and composer input",
          Report("chat-hit-testing.json"), event_simulate=True),
    Suite("test_blender_dialog_confirm_arming.py", GUI, "A disclosing confirmation dialog: a Return queued before its "
          "first paint runs nothing (an ordinary dialog's does); its size is Blender's measurement, not the estimate",
          Report("dialog-confirm-arming.json"), event_simulate=True),
    Suite("test_blender_chosen_tools.py", GUI, "The composer's + menu and Start from a base mesh: menu, chip, fit, "
          "the Send step, every base mesh timed, the staged path", Report("chosen-tools.json", require_complete_phase=True)),
    Suite("test_blender_shot_video_gui.py", GUI, "Make Video from This Shot from the + menu in Director: the row, the "
          "click's three render jobs, the chat row and library frames after, settings put back, screenshots",
          Report("shot-video-gui.json", require_complete_phase=True), default_chat=True, timeout=480, harness=True,
          event_simulate=True),
    Suite("test_blender_chat_popovers.py", GUI, "Native GPU/modal model picker",
          Report("chat-popovers.json", require_complete_phase=True), harness=True),
    Suite("test_blender_chat_usage.py", GUI, "The usage bar and its card: API key, plan windows, Arabic, draw cost",
          Report("chat-usage.json", require_complete_phase=True), options_env=("ANGELO_QA_USAGE_SKIP",),
          notes="Receipts and plan windows are fixture data; no provider calls."),
    Suite("test_blender_checkpoint_restore_ui.py", GUI, "Scene recovery, injected faults and Undo Restore UI",
          Report("checkpoint-restore-ui.json"), event_simulate=True, serial=True),
    Suite("test_blender_restore_pixels.py", BACKGROUND,
          "Restore and Undo restore name the unsaved image pixel edits no snapshot holds, and the image lacks them",
          Report("restore-pixels.json")),
    Suite("test_blender_checkpoints.py", BACKGROUND, "Native snapshot capture/restore of scene and files",
          marker="ANGELO_CHECKPOINT_TEST_OK", harness=True),
    Suite("test_blender_restore_keeps_file.py", BACKGROUND,
          "After Restore and Undo restore the person's own file is the document, saved with its path style",
          Report("restore-keeps-file.json")),
    Suite("test_blender_restore_keeps_file_gui.py", GUI,
          "After a Restore: the title bar, the Save question, the close dialog, the update card and the quit prompt",
          Report("restore-keeps-file-gui.json", require_complete_phase=True), event_simulate=True, serial=True),
    Suite("test_blender_update_restart_settle.py", GUI,
          "Restart to Update's hand-over with Blender's real save timing, Director: Save hands over once with the "
          "file read as saved and its stamp still matching later; Don't Save hands over once with a matching stamp; "
          "an edit right after the save never hands over and says Angelo did not restart",
          Report("update-restart-settle.json", require_complete_phase=True), default_chat=True, timeout=300,
          platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS,
          notes="launch is a recorder: no installer runs and Angelo does not quit. Stand-in claude/codex CLIs "
                "(fake_provider_cli.py) answer start-up sign-in checks; no account or inference."),
    Suite("test_blender_update_restart_save_as_gui.py", GUI,
          "Save and Restart's own Save As, Director: a real File Browser running the restart's own operator; its "
          "Cancel and the restart's unregister end it with no browser left without controls; a Save Copy meanwhile "
          "never hands over; its Save writes the name shown and hands over once",
          Report("update-restart-save-as-gui.json", require_complete_phase=True), default_chat=True, timeout=300,
          platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS,
          notes="launch is a recorder: no installer runs and Angelo does not quit. Stand-in claude/codex CLIs "
                "(fake_provider_cli.py) answer start-up sign-in checks; no account or inference."),
    Suite("test_blender_compiled_core.py", BACKGROUND, "Compiled RNA, editor buffers and save/load",
          Report("compiled-core.json")),
    Suite("test_blender_compiled_gui.py", GUI, "Compiled editor picker, bootstrap, docking and drops",
          Report("compiled-gui.json", require_complete_phase=True), event_simulate=True,
          notes=INSTALLED_HOST),
    Suite("test_blender_chat_usage_live.py", LIVE, "The usage bar, card and live token count on two short real turns",
          Report("chat-usage-live.json"), window=True, live_env=("ANGELO_QA_LIVE", "ANGELO_QA_USAGE_CONNECTIONS", REAL_PROVIDERS),
          notes="Two read-only turns on the Claude subscription in a dedicated connection store; refuses any other."),
    Suite("test_blender_gemini_subscription_live.py", LIVE,
          "A Gemini subscription on the person's own Google plan: Connect, Carbon, the approval card, Team and policy "
          "refusals", Report("gemini-subscription-live.json"), window=True, harness=True,
          live_env=("ANGELO_QA_LIVE", "ANGELO_QA_GEMINI_CONNECTIONS", "ANGELO_QA_GEMINI_PHASE"),
          options_env=("ANGELO_POLICY_FILE",),   # The policy phase's only: the suite refuses it in the others.
          timeout=1800,   # Up to ten minutes for the person's sign-in page, then the turns; the app quits at the end.
          notes="--allow-live --include test_blender_gemini_subscription_live, one ANGELO_QA_GEMINI_PHASE at a time "
                "(personal, team, policy with ANGELO_POLICY_FILE). The suite clicks as the person (C's harness); the "
                "person finishes Google's personal sign-in (personal) or the Angelo Team sign-in with a seat (team) in "
                "their browser. Bills that plan's quota. A dedicated connection store."),
    Suite("test_blender_cross_provider_live.py", LIVE, "Real Codex and Claude handoff and delegation",
          Report("cross-provider-live.json"), window=False,
          live_env=("ANGELO_QA_LIVE_BOTH", "ANGELO_QA_CLAUDE_STATE_DIR", "ANGELO_QA_CLAUDE_CONNECTION_ID", REAL_PROVIDERS),
          notes="Bills the account-2 Codex profile (ANGELO_TEST_REAL_PROVIDERS) and the Claude test connection."),
    Suite("test_blender_derived_checks.py", BACKGROUND, "Derived program checks on real staged data and commits",
          Report("results.json")),
    Suite("test_blender_correction_schemas.py", BACKGROUND, "Invalid parameter schema feedback and corrected native actions",
          Report("correction-schemas.json"), serial=True, extra_args=("--threads", "2")),
    Suite("test_blender_complete_checks.py", BACKGROUND, "Complete program checks, retained previews and bounded work",
          Report("complete-checks.json", "all_passed"), serial=True, extra_args=("--threads", "2"),
          options_env=("ANGELO_COMPLETE_PHASE", "ANGELO_QA_CONCURRENT_NATIVE_JOBS", "ANGELO_CAPTURE_LARGE_RESULT",
                       "ANGELO_COMPLETE_TRIALS", "ANGELO_COMPLETE_JOURNAL")),
    Suite("test_blender_complete_review_ui.py", GUI, "Complete approval reviews, bounded layout and file-load lifecycle",
          Report("complete-review-ui.json", require_complete_phase=True), event_simulate=True, serial=True,
          extra_args=("--threads", "2"), timeout=960, harness=True),
    Suite("test_blender_material_identity.py", BACKGROUND, "Private material identity and staged sharing policies",
          Report("material-identity.json"), serial=True, extra_args=("--threads", "2")),
    Suite("test_blender_partial_checks.py", BACKGROUND,
          "Partial typed verification and exact qualified unlink obligations",
          Report("partial-checks.json", "passed"), serial=True, extra_args=("--threads", "2")),
    Suite("test_blender_commit_fidelity.py", BACKGROUND,
          "Commits reproduce their measured stage: linked duplicates, injected losses roll back, dependents, guard cost",
          Report("commit-fidelity.json"),
          timing_headroom=TimingHeadroom(400.0, 40.006, 57.210, "2000_direct_median_ms", "ms")),
    Suite("test_blender_typed_review.py", BACKGROUND,
          "Linked copies end on their root's materials; frame moves refuse only keyed writes; orbit cameras' time",
          Report("typed-review.json")),
    Suite("test_blender_typed_review3.py", BACKGROUND,
          "What places a camera from RNA; keyed configure paths; name-only keeps; applied graphs beside a World",
          Report("typed-review3.json")),
    Suite("test_blender_typed_review4.py", BACKGROUND,
          "Drivers and node groups followed; stated defaults applied; shared graphs; rotation modes; poll resume",
          Report("typed-review4.json")),
    Suite("test_blender_camera_guards.py", BACKGROUND,
          "Orbit cameras read again at commit (moved, frame update, markers, deleted); context and quoted driver paths",
          Report("camera-guards.json")),
    Suite("test_blender_kept_values.py", BACKGROUND,
          "Later material edits, unkeyed edits kept, in-program sharing refused early, key frame, UV map, drivers, "
          "copies as Shift+D's",
          Report("kept-values.json")),
    Suite("test_blender_commit_orphans.py", BACKGROUND,
          "Data a commit's swaps replaced is freed (Undo/Redo restore it); shared, faked, pointed-at, linked kept",
          Report("commit-orphans.json")),
    Suite("test_blender_commit_orphans_production.py", BACKGROUND,
          "The production commit (program_undo with the native bridge) frees what its swaps replaced, to a fixed "
          "point; Undo/Redo; driver-held and deleted data kept and listed",
          Report("commit-orphans-production.json"), harness=True),
    Suite("test_blender_driver_isolation.py", BACKGROUND,
          "Drivers: a Python-defined destination and reads outside the stage refuse before staging evaluates",
          Report("driver-isolation.json")),
    Suite("test_blender_stage_key_references.py", BACKGROUND,
          "Staging reference preservation and commit remapping for out-of-set Key and non-Key driver targets",
          Report("stage-key-references.json"), serial=True, harness=True),
    Suite("test_blender_kept_settings.py", BACKGROUND,
          "Settings a call leaves out stay: every typed modifier, constraint and Principled input against Blender's",
          Report("kept-settings.json"), timeout=900),
    Suite("test_blender_geometry_measures.py", BACKGROUND,
          "Only checks that can see a geometry change certify it; point-rewriting settings; refusals before approval",
          Report("geometry-measures.json")),
    Suite("test_blender_bound_obligations.py", BACKGROUND, "Bound material obligations, provenance and retained previews",
          Report("bound-obligations.json", "passed"), serial=True, extra_args=("--threads", "2")),
    Suite("test_blender_property_set.py", BACKGROUND, "property_set on objects, data and scene settings; RNA checks and Undo",
          Report("property-set.json")),
    Suite("test_blender_settings_owners.py", BACKGROUND,
          "Settings commits on cloth, soft body, hair, driven and Pose Mode owners, also after playback or a "
          "cache-only change before Accept; unaliased Studio cameras through a retained preview; camera-only "
          "Studio beside strips; saved-project relative paths, Save As and asset-import Undo preserving 3D cursor; "
          "and 13-type read-only mesh attribute parity",
          Report("settings-owners.json"), options_env=("ANGELO_SETTINGS_OWNERS_CASE",)),
    Suite("test_blender_settings_workspace_undo_gui.py", GUI,
          "Switching workspaces, inspecting duplicated/Skin meshes, and filtered/View-Layer/drag-drop Custom Sort "
          "Outliners never add an empty Undo stop or corrupt persistent custom sort ranks",
          Report("settings-workspace-undo.json"), event_simulate=True,
          options_env=("ANGELO_WORKSPACE_UNDO_CASE",)),
    Suite("test_blender_game_physics.py", BACKGROUND,
          "Game physics: settings audit, property_set with Undo, the OMI export tree, round-trip import, Godot "
          "suffixes, findings and the web merge", Report("game-physics.json")),
    Suite("test_blender_world.py", BACKGROUND, "world_configure: background, environment image, shared Worlds and Undo",
          Report("world.json")),
    Suite("test_blender_web_world_key.py", BACKGROUND,
          "The web World picture's key against every shader node type: each setting, nested data and value changes "
          "it, editor-only edits keep it, what can't be read is never reused after an edit",
          Report("results.json"), notes="No render, provider, account or network."),
    Suite("test_blender_web_preview_key.py", BACKGROUND,
          "The live web preview's key against every writable scene, render and colour-management setting: each "
          "edit that changes the web export schedules a re-export, a selection doesn't; the key's cost",
          Report("results.json"), timeout=240, notes="Writes temporary files only; no provider, account or network."),
    Suite("test_blender_web_preview_bake.py", BACKGROUND,
          "A live preview export made while the World's picture (a baked Sky, an HDRI) is being made carries the "
          "picture the page shows, marked pending, never no light",
          Report("results.json"), timeout=300, notes="Bakes one Sky twice in a background Angelo; no provider, "
          "account or network."),
    Suite("test_blender_web_link_delta.py", BACKGROUND,
          "The web link's live frames with the real glTF exporter: unique stable keys (instances, bones), a one-object "
          "change exports that object alone, digests that move only with what the page shows (shape keys, lights, "
          "painted images), stubs for known images, removals, and full against delta export times",
          Report("web-link-delta.json"), notes="Writes temporary files only; no provider, account or network."),
    Suite("test_blender_web_link_changes.py", BACKGROUND,
          "What the web link's live frames count as changed: pixel writes with no depsgraph update (the native "
          "pixel revision, also while a check waits), data whose users only the depsgraph knows, and rewritten "
          "tile, frame and renamed files reach the page on their own",
          Report("web-link-changes.json"), notes="Writes temporary files only; no provider, account or network."),
    Suite("test_blender_web_link_cost.py", BACKGROUND,
          "What a web-link delta costs to decide as geometry-nodes instances grow (10k, 100k, 1M) beside a typical "
          "scene: flat, never a walk of every instance",
          Report("web-link-cost.json"), timeout=600, serial=True,
          notes="Writes temporary files only; no provider, account or network. Times are relative to each other."),
    Suite("test_blender_image_source_revision.py", BACKGROUND,
          "Image.angelo_source_revision: changes on reload, a new path, packing and unpacking, and a file changed "
          "on disk read again after its buffers were freed; never on reading, re-reading an unchanged source, "
          "freeing buffers, undo or a pixel edit; values never repeat",
          Report("image-source-revision.json"), notes="Writes temporary files only; no provider, account or network."),
    Suite("test_blender_engine_link_frame_changes.py", BACKGROUND,
          "The engine link schedules a live export after edits that end in a frame change, a frame change of an "
          "animated scene, and an untagged edit the executor reports; a selection schedules none",
          Report("results.json"), notes="No provider, account or network."),
    Suite("test_blender_engine_link_key.py", BACKGROUND,
          "The engine link's live key against every writable scene and render setting, for each engine's live glTF "
          "options: each edit that changes the live .glb schedules a live export, a selection doesn't; the key's cost",
          Report("results.json"), timeout=300, notes="Writes temporary files only; no provider, account or network."),
    Suite("test_blender_web_export_gltfpack.py", BACKGROUND,
          "The web export's KTX2 route through a gltfpack stand-in: flags, the look and World picture put back "
          "after gltfpack, the budget, and the WebP fallback",
          Report("results.json"), timeout=240, notes="Writes temporary files only; no provider, account or network."),
    Suite("test_blender_visibility_gaps.py", BACKGROUND,
          "Frame-free revisions across a frame change, where typed programs end (Math, mesh limits, leftovers "
          "a save writes) and script ids, in the compiled app",
          Report("visibility-gaps.json"), timeout=240,
          notes="Saves and reopens one temporary file; no provider, account or network.", harness=True),
    Suite("test_blender_world_light.py", BACKGROUND,
          "The World's sun and brightness facts against Cycles renders and Blender's own save: the bearing "
          "convention, the view-transform reading, the measured sky table, results and the settings read",
          Report("world-light.json"), timeout=240,
          notes="Tiny Cycles CPU renders; no provider, account or network."),
    Suite("test_blender_rc10_gaps.py", BACKGROUND,
          "Revisions the host left out (read-backs, small revisions, the scene settings), "
          "rule-based selection up to the mesh limit and the facts typed results carry",
          Report("rc10-gaps.json"), timeout=240, notes="No provider, account or network.", harness=True),
    Suite("test_blender_route_parity.py", BACKGROUND,
          "Route parity for data on fresh results (a script, checked and preview programs, a light, the World, "
          "lookups): every field reaches every route or a registered filter drops it",
          Report("route-parity.json"), timeout=240, options_env=("ANGELO_ROUTE_PARITY_RECORD",),
          notes="No provider, account or network. ANGELO_ROUTE_PARITY_RECORD=<folder> also writes the fresh results "
                "as a corpus file (route_parity_corpus.py's format) to refresh the host suite's corpus.", harness=True),
    Suite("test_blender_motion_readback.py", BACKGROUND,
          "Where animated objects are at a few frames: held-out rigs against Blender's own evaluation, the scene "
          "put back, results of scripts, programs and angelo_scene_object frames, not-measured cases, cost",
          Report("motion-readback.json"), timeout=240,
          timing_headroom=TimingHeadroom(1.6, 0.152, 0.200, "large_scene_s", "s"),
          notes="Bakes one small cloth cache; no provider or network.",
          harness=True),
    Suite("test_blender_motion_guards.py", BACKGROUND,
          "The motion read's guards: negative frames, simulation zones, static hair, bone and deform parents, "
          "scope, unevaluated objects, instancers, budgets, Python handlers, revisions, shape keys, wall time",
          Report("motion-guards.json"), timeout=300,
          timing_headroom=TimingHeadroom(1.0, 0.445, 0.499, "heavy_read_over_bound", "ratio"),
          notes="No provider or network.", harness=True),
    Suite("test_blender_motion_candidates.py", BACKGROUND,
          "What a motion read finds and states past its caps: edits past the change list, rig curves, drivers and "
          "NLA strips; particle and vertex instances; a null box past the instance cap; Pose mode; budgets",
          Report("motion-candidates.json"), timeout=300,
          # Headroom evidence covers only the measured 1.0 s frames_read_subsurf_s check; the 200 ms box-read
          # (boxes_never_evaluate_a_subdivided_mesh) and 50 ms early-refusal (a_held_scene_is_refused_before_its_scans)
          # checks are unmeasured for concurrency headroom.
          timing_headroom=TimingHeadroom(1.0, 0.0047, 0.0054, "frames_read_subsurf_s", "s"),
          notes="No provider or network.", harness=True),
    Suite("test_blender_motion_interface.py", GUI,
          "A motion read in the interface: unkeyed edits outlive Blender's notifiers; no frame subscriber runs",
          Report("motion-interface.json", require_complete_phase=True), notes="No provider or network."),
    Suite("test_blender_script_renames.py", BACKGROUND,
          "Names Blender gave a script's data-blocks in place of the names asked for, against Blender 5.2's own "
          "naming: assigned names, appends, imports and overrides, the cap, the read limit and the costs",
          Report("script-renames.json"), timeout=300, notes="No provider, account or network.", harness=True),
    Suite("test_blender_script_api_notes.py", BACKGROUND,
          "Renamed 4.x names a script's result notes, checked against 5.2, and what a real World shows",
          Report("script-api-notes.json")),
    Suite("test_blender_modifier_stack.py", BACKGROUND, "New modifier types, stack remove/move/apply, rollback and Undo",
          Report("modifier-stack.json")),
    Suite("test_blender_modifier_rollback_inputs.py", BACKGROUND,
          "A removed modifier comes back exactly on rollback: 5.3 Geometry Nodes inputs and every owned store",
          Report("modifier-rollback-inputs.json")),
    Suite("test_blender_object_management.py", BACKGROUND, "Rename, duplicate, delete, apply transforms, origin, collections",
          Report("object-management.json")),
    Suite("test_blender_custom_normals_transform.py", BACKGROUND,
          "Custom normals survive the typed apply, Mesh.transform() with flip_normals() and Blender's Apply",
          Report("custom-normals.json"), needs_opengl=True),   # A Workbench render of the shading before and after.
    Suite("test_blender_color_config.py", BACKGROUND,
          "Colour-space writes under the OCIO configurations a 5.3 Project can switch to (ACES 1.3, 2.0)",
          Report("color-config.json"), timeout=900),
    Suite("test_blender_animation_edits.py", BACKGROUND, "Key delete/configure, shape keys, NLA push-down, rollback and Undo",
          Report("animation-edits.json")),
    Suite("test_blender_revision_deformers.py", BACKGROUND,
          "Revisions follow every deformer object (RNA-pinned pointer set) across frames",
          Report("revision-deformers.json")),
    Suite("test_blender_constraints.py", BACKGROUND, "Limit, Damped Track, Copy Transforms and Child Of constraints with Undo",
          Report("constraints.json")),
    Suite("test_blender_uv_tools.py", BACKGROUND, "Smart UV Project and Pack Islands with derived checks and Undo",
          Report("uv-tools.json")),
    Suite("test_blender_mesh_tools.py", BACKGROUND, "Mesh subdivide and delete with topology steps and Undo",
          Report("mesh-tools.json")),
    Suite("test_blender_mesh_bend.py", BACKGROUND, "mesh_bend bows, refusals, Undo; an arched footbridge in one program",
          Report("mesh-bend.json")),
    Suite("test_blender_join_separate.py", BACKGROUND, "Join meshes and separate parts with materials, collections and Undo",
          Report("join-separate.json")),
    Suite("test_blender_program_temporaries.py", BACKGROUND,
          "Parts joined, cutters deleted and texts converted away in one program: never committed, one Undo",
          Report("program-temporaries.json")),
    Suite("test_blender_program_temporaries_production.py", BACKGROUND,
          "Temporaries beside a person's deletion through Controller approval, the native CommitScope and Undo/Redo",
          Report("program-temporaries-production.json"), harness=True),
    Suite("test_blender_visibility.py", BACKGROUND, "Object eye and collection visibility on the bound view layer with Undo",
          Report("visibility.json")),
    Suite("test_blender_material_images.py", BACKGROUND, "Image-texture materials from loaded images, suspend-safe, with Undo",
          Report("material-images.json")),
    Suite("test_blender_curves.py", BACKGROUND, "Explicit curve points and curve/text conversion to meshes with Undo",
          Report("curves.json")),
    Suite("test_blender_operator_run.py", BACKGROUND, "Allow-listed C operators on staged copies: modes, refusals and Undo",
          Report("operator-run.json")),
    Suite("test_blender_operator_run_safety.py", BACKGROUND, "operator_run refusals, bounds and commit fidelity on real operators",
          Report("operator-run-safety.json"),
          timing_headroom=TimingHeadroom(0.5, 0.0203, 0.0309, "edge_face_add_wire_all_s", "s")),
    Suite("test_blender_operator_run_families.py", BACKGROUND, "operator_run transforms, Grease Pencil, hair and text "
          "on staged copies with Undo", Report("operator-run-families.json")),
    Suite("test_blender_operator_run_objects.py", BACKGROUND, "operator_run constraint and data-local object operators "
          "with commit, rollback and Undo", Report("operator-run-objects.json")),
    Suite("test_blender_operator_run_windows.py", GUI, "Staged operators keep the stage scene with a second window open",
          Report("operator-run-windows.json")),
    Suite("test_blender_property_paths.py", BACKGROUND, "Every property_set path against installed RNA; light, camera and render writes",
          Report("property-paths.json")),
    Suite("test_blender_generic_settings.py", BACKGROUND, "Generic modifiers, constraints and nodes with read-back and Undo",
          Report("generic-settings.json")),
    Suite("test_blender_commit_names.py", BACKGROUND, "Committed edits keep data, Action, material, node-group and World names",
          Report("commit-names.json")),
    Suite("test_blender_stage_path_getters.py", BACKGROUND,
          "Six actual RNA callback guards: getter, setter, transform and named-collection lookup stay untouched",
          Report("results.json"), timeout=120,
          notes="Requires the reviewed native RNA ABI; actual six-case counts and zero failures/errors/skips/soft passes are recorded."),
    Suite("test_blender_stage_id_hazards.py", BACKGROUND,
          "Staged copies: one per live material, free suffixed names, correctable ALL_USERS refusal, leftover data",
          Report("stage-id-hazards.json")),
    Suite("test_blender_stage_id_review_fixes.py", BACKGROUND,
          "Long names never fail checks, Worlds and copies are named as committed, no private name in a refusal, "
          "new objects commit into their staged collections",
          Report("stage-id-review-fixes.json")),
    Suite("test_blender_new_object_identity.py", BACKGROUND,
          "New objects keep their collections and reported names when the artist takes their names during approval",
          Report("new-object-identity.json")),
    Suite("test_blender_previously_excluded.py", BACKGROUND,
          "Blender's hidden previously-excluded flag: exact visibility predictions and exact rollback",
          Report("previously-excluded.json")),
    Suite("test_blender_coverage_tasks.py", BACKGROUND, "Live-eval coverage task set graded without a model",
          Report("coverage-tasks.json")),
    Suite("test_blender_survey_tasks.py", BACKGROUND, "Live-eval request-survey checks, answers and fixtures graded "
          "without a model", Report("survey-tasks.json")),
    Suite("test_blender_gate_answers.py", BACKGROUND, "Gate sets at version 2: every edit and question of the long "
          "set graded without a model, on both benchmark sides' routes", Report("gate-answers.json")),
    Suite("test_blender_bones.py", BACKGROUND, "bone_set rest edits, Bone/PoseBone settings, pose commit, stale gates and Undo",
          Report("bones.json")),
    Suite("test_blender_program_bone_depth.py", BACKGROUND, "Programs on deep hierarchies (humanoid rigs with fingers, "
          "long chains, nested bone collections and node frames) bind, commit and undo; links equal the old walk's",
          Report("bone-depth.json"), timeout=900),
    Suite("test_blender_program_struct_views.py", BACKGROUND, "Programs see every RNA view of their inputs (collision, "
          "display, field) and pose bones' and bones' ID properties; link-free collections; fingerprint timings",
          Report("struct-views.json"), timeout=900),
    Suite("test_blender_program_read_inputs.py", BACKGROUND, "Input admission: a mesh shared with an object in Edit "
          "Mode or a dynamic-topology Sculpt session is refused at bind and at commit, naming that object",
          Report("read-inputs.json")),
    Suite("test_blender_engine_skeleton.py", BACKGROUND, "The engine-skeleton check through angelo_skeleton_check's "
          "host route: Rigify's metarig and generated rig against Unreal, Unity and Godot (roles by layout, the DEF- "
          "prefix Unreal keeps), a skinned rig's influences, constraint, driver, scale and A-pose, the refusals, "
          "and nothing in the scene changed", Report("engine-skeleton.json"), notes="No provider, account or network."),
    Suite("test_blender_rig_tools.py", BACKGROUND, "Hand-rigging tools on skinned metaball hands: detection, palm "
          "normals, skinning against Blender's, fused fingers, weight cuts, the fold-to-limit fist applied through a "
          "scene program and read back", Report("rig-tools.json"), gui_superset=True,
          notes="With --gui it adds the picture tools: hand views, a fist picture and a range sheet."),
    Suite("test_blender_w25_finger_collision.py", BACKGROUND,
          "Skinned-mesh finger-to-prop collision & grab engine: read-only angelo_rig_hand_grab, staged "
          "hand_grab_prop ($alias props, WRAP/RESOLVE/RELEASE, Undo), multi-frame animation bake, "
          "bpy.ops.angelo.hand_grab_prop operator and self-body thigh contact verified on real depsgraph meshes",
          Report("results.json"), notes="No provider, account or network."),
    Suite("test_blender_hand_grab_card_gui.py", GUI,
          "The Hand Grab card in Director: opened from the + menu on a skinned hand with a rod, Right and Apply close "
          "the fingers within the clearance on the mesh Blender shows and one Undo puts them back, a rod through the "
          "palm and a Mirror on the skin are refused on the card by name with the pose unchanged, Release, Done",
          Report("hand-grab-card-gui.json", require_complete_phase=True), timeout=300, event_simulate=True,
          default_chat=True, notes="No provider, account or network."),
    Suite("test_blender_hand_grab_rigs.py", BACKGROUND,
          "Hand Grab claims only grabs it made: rods across skinned metaball hands (flat and curled rest poses, both "
          "sides) are wrapped within the clearance or refused with the pose unchanged, measured on Blender's evaluated "
          "mesh; on Rigify's generated rig the grab poses its finger controls (keys too), never its deforming bones",
          Report("hand-grab-rigs-all.json"), notes="No provider, account or network. table:<hand> runs a whole grid."),
    Suite("test_blender_hand_grab_displayed.py", BACKGROUND,
          "Hand Grab judges the mesh Blender displays: under Subdivision and a Displace every finished grab keeps the "
          "clearance and touches the rod, swelling into it is refused; a prop that reads the armature through a node "
          "group follows its pose; a body mirrored relative to its armature keeps its inside; layered keys land on the "
          "playing layer; each route admits only what it can reproduce (hidden emitters, nested instancers, weights "
          "before the Armature, cached targets, every Simplify setting)",
          Report("hand-grab-displayed-all.json"), notes="No provider, account or network."),
    Suite("test_blender_hand_grab_stacks.py", BACKGROUND,
          "Hand Grab checks stacks that build geometry on the skin: a Mirror or Array copy far from the hand is the "
          "rest of the body, one against the hand is refused by name; Solidify and node-group refinement keep the "
          "clearance; instanced or realized studs are never certified inside the rod",
          Report("hand-grab-stacks-all.json"), notes="No provider, account or network."),
    Suite("test_blender_hand_inherit.py", BACKGROUND, "Hand tools' predicted poses against Blender's evaluated pose "
          "for every bone inheritance setting, the refusals, and (--timing) the fist with unrelated vertices",
          Report("hand-inherit.json")),
    Suite("test_blender_particles.py", BACKGROUND, "Particle systems, particle_set and Distribute Points with Undo",
          Report("particles.json")),
    Suite("test_blender_anim_keys.py", BACKGROUND, "Key configure/edit, F-Curve modifiers, key copy, shared Actions and Undo",
          Report("anim-keys.json"),
          timing_headroom=TimingHeadroom(1.0, 0.0711, 0.1091, "max_kernel_s", "s")),
    Suite("test_blender_anim_structure.py", BACKGROUND, "action_set, nla_edit and marker_edit: intents, rebuilds and Undo",
          Report("anim-structure.json")),
    Suite("test_blender_nla_scalar_index.py", BACKGROUND,
          "NLA evaluation of a curve whose array index does not fit its property: a single-value curve at index 1 "
          "animates as the index-0 control and plain action evaluation, an array index past the length writes "
          "nothing, both again after save and reopen",
          Report("nla-scalar-index.json"), extra_args=("--debug-memory",),
          notes="Before the fix the NLA wrote past a one-value snapshot (heap corruption, \"end corrupt\" under "
                "--debug-memory) and the property never animated; no account or network."),
    Suite("test_blender_node_edit.py", BACKGROUND, "node_edit on material, Geometry Nodes and World trees with sharing and Undo",
          Report("node-edit.json")),
    Suite("test_blender_render_setup.py", BACKGROUND,
          "A physical sky, the audited Cycles settings and a whole lighting request in one program",
          Report("render-setup.json")),
    Suite("test_blender_parallel_workers.py", BACKGROUND,
          "Worker Blenders: four chats each build a held-out part in their own worker through RemoteExecutor; "
          "snapshots, approvals, refusals, saved parts and a worker that dies",
          Report("parallel-workers.json"), timeout=600, serial=True, needs_opengl=True,
          # --jobs 8 concurrency unverified (skipped under ANGELO_QA_NO_OPENGL=1); keep running alone.
          variants=WORKER_CHAT_HOST, harness=True),   # A worker's picture draws.
    Suite("test_blender_worker_python.py", BACKGROUND,
          "Worker Python: a worker chat's script under the lead's rules, run in its worker Blender: the card and "
          "exact-code review, one worker Undo step, the saved part; Auto, trusted, Always allow and the lead's "
          "inherited trust; stale, forged and file-loading scripts refused; a hidden load contained; save-as; "
          "raises; Angelo's main thread never waits; other traffic while a card waits",
          Report("worker-python.json"), timeout=600, serial=True, needs_opengl=True,
          # --jobs 8 concurrency unverified (skipped under ANGELO_QA_NO_OPENGL=1); keep running alone.
          variants=WORKER_CHAT_HOST, harness=True),   # Workers draw, as parallel_workers.
    Suite("test_blender_live_view.py", BACKGROUND,
          "Live views of worker parts: private Mains read after each worker save, drawn offscreen, never in a saved "
          "main file; the input hold; navigation; tiles, progress and merged state; the worker's own size",
          Report("live-view.json"), timeout=600, needs_opengl=True,
          variants=WORKER_CHAT_HOST, harness=True),   # gpu.init() and offscreen draws.
    Suite("test_blender_view_pool_exit.py", BACKGROUND,
          "A Blender that drew views quits cleanly however its exit runs: plain, exit_pre cleared, a later exit "
          "handler that draws, sys.exit, a render between draws, a drain right after a render, a drain inside a "
          "render callback holding the draw lock, a load_pre handler's draw, and a fresh offscreen after a file load "
          "with load_pre cleared",
          Report("view-pool-exit.json"), timeout=600, needs_opengl=True,
          notes=INSTALLED_HOST),   # Child Blenders draw offscreen.
    Suite("test_blender_object_bounds.py", BACKGROUND,
          "Every size reader (Blender's bounds and dimensions, each instance's box, the live part's size, Angelo's "
          "script bounds, per-turn dimensions and framing) against held-out geometry's own truth",
          Report("object-bounds.json"), timeout=120),
    Suite("test_blender_gn_radius_bounds.py", BACKGROUND,
          "Each evaluated component's radius counts in an object's size where it draws, on every original type "
          "(mesh, curve, text, surface, empty, curves, point cloud, volume, Grease Pencil): points and strokes keep "
          "it, curves only on a Curves object; joins and two radii, exact min/max in every reader",
          Report("gn-radius-bounds.json"), timeout=120),
    Suite("test_blender_rail_main_view.py", BACKGROUND,
          "The Main tile's picture as ruled (R3-M2): the scene camera, then the artist's view, each only if the "
          "geometry fills FILL of its grid of cells, else the geometry bounds, decided afresh at each redraw, drawn "
          "and saved on held-out scenes at millimetre to kilometre scale; the choice's cost in decision pictures at "
          "2,000 and 8,000 objects and ~200k instances",
          Report("rail-main-view.json"), timeout=300, serial=True, needs_opengl=True),
          # gpu offscreen draws; --jobs 8 concurrency unverified (skipped under ANGELO_QA_NO_OPENGL=1), keep alone.
    Suite("test_blender_view_warm.py", BACKGROUND,
          "The native half of an agent view's shader wait: shader_state counts only the materials EEVEE asks for "
          "(not a Bounds mesh's, a point cloud's second slot, or slots under a material override); a compile-ahead "
          "draw queues them; draw(only=) leaves every object drawn and visible, after a refusal and a re-evaluation",
          Report("view-warm.json"), timeout=180, serial=True, needs_opengl=True,   # gpu offscreen draws.
          # It times a compile-ahead draw against a synchronous render: a GPU shader compiler's behaviour, which a
          # software rasterizer turns around (llvmpipe: a steady 0.40 where a GPU gives under a third).
          inputs=("hardware_gpu",), options_env=("ANGELO_QA_GPU_RENDERER",)),
    Suite("test_blender_compile_ahead.py", BACKGROUND,
          "Compile-ahead draws prepare a view off the main thread (inventory C5): a first draw of new materials "
          "queues their Metal pipeline states instead of building them, they build in the background and the view "
          "builds none; a new LIT world is queued, never compiled in the draw, on every backend; the view then shows "
          "each material and the world in its own colour; deleted materials and a quit with builds pending are safe",
          Report("compile-ahead.json"), timeout=240, needs_opengl=True),   # gpu offscreen draws.
    Suite("test_blender_compile_ahead_window.py", GUI,
          "A world a compile-ahead draw queued is waited for, never stood in for, by the person's viewport, "
          "render.opengl and an F12 render that meet it still queued: each waits for a shader and shows the world",
          Report("compile-ahead-window.json"), timeout=240,
          # It reads the viewport from a screenshot of the window, which a software OpenGL window on a virtual display
          # gives black: skipped there with that reason, by what the window can do, never by platform.
          inputs=("window_capture",), options_env=("ANGELO_QA_WINDOW_CAPTURE",)),
    Suite("test_blender_parallel_below_bar.py", BACKGROUND,
          "Below the bar (a background Angelo, unforced): the machine check fails, no worker tool is declared, no "
          "rail, live view, hold or timer is registered, nothing GPU-related is made, and Settings says what it needs",
          Report("parallel-below-bar.json"), timeout=120,
          variants=WORKER_CHAT_HOST),
    Suite("test_blender_parallel_lead.py", BACKGROUND,
          "The lead's angelo_workers_start through Angelo's executor: two real workers with chats, live scenes, "
          "tiles and briefs; the person's chat stays active; status; refusals",
          Report("parallel-lead.json"), timeout=300,
          variants=WORKER_CHAT_HOST, harness=True),
    Suite("test_blender_worker_pool.py", BACKGROUND,
          "Warm workers: starts that take a worker launched ahead against cold starts (start to brief); one worker "
          "process builds two parts, the second with a new chat and its own number, nothing of the first in it, "
          "both merging; untaken workers stop after their idle time and at a turn's end",
          Report("worker-pool.json"), timeout=600,
          timing_headroom=TimingHeadroom(1.0, 0.115, 0.129, "ahead_over_cold_median", "ratio"),
          variants=WORKER_CHAT_HOST, harness=True),
    Suite("test_blender_parallel_merge.py", BACKGROUND,
          "The lead's angelo_workers_merge: four held-out parts from real workers placed into its scene; linked "
          "copies with their hierarchy, modifiers and a per-placement material variant; one Undo step; refusals "
          "change nothing; an ordinary saved file",
          Report("parallel-merge.json"), timeout=600,
          variants=WORKER_CHAT_HOST, harness=True),
    Suite("test_blender_parallel_merge_materials.py", BACKGROUND,
          "Per-placement material swaps reach every material a copy shows: slots by their evaluated material, a "
          "modifier's own material, Geometry Nodes inputs and Set or Replace Material in nested groups; each copy "
          "checked before and after; a swap a node reads, or instancing a placement cannot own, refused with "
          "nothing added",
          Report("parallel-merge-materials.json"), timeout=600,
          variants=WORKER_CHAT_HOST, harness=True),
    Suite("test_blender_parallel_merge_privacy.py", BACKGROUND,
          "Nothing of a worker's own reaches the person's file through a merge: its Scene, the part file's Library, "
          "weak references and paths into Angelo's private folders, checked in the saved file's bytes (saved and "
          "unsaved lead, after Undo and Redo); private images, fonts and sounds packed, the person's own texture kept",
          Report("parallel-merge-privacy.json"), timeout=300, harness=True,
          timing_headroom=TimingHeadroom(30.0, 4.88, 6.83, "long_text_merge_s", "s")),
    Suite("test_blender_redo_packed_linked_tracking.py", BACKGROUND,
          "Redo after an Undo of packed linked data that only the person's linked data uses never crashes (fixed "
          "for 2.0.0): red if the packed case or its unpacked control crashes again",
          Report("fixture/report.json"), timeout=900,
          host_args=("--binary", "{binary}", "--out", "{qa}/fixture"),
          notes="Host-Python driver; two --background children with Angelo's add-on disabled, each with its own HOME "
                "and temporary folder outside the suite's (a crash log, from a regression, is kept renamed)."),
    Suite("test_blender_parallel_merge_instances.py", BACKGROUND,
          "Per-placement material swaps checked on everything a placement shows: collection instances, nested ones "
          "included, and particle instances; a swap every placement makes merges (Geometry Nodes or slot materials, "
          "a kit-bash part, one placement owning its instancer); a disabled Boolean and a particle member weighted "
          "zero merge; a swap reaching, or reached by, another placement that does not make the same swap (instances, "
          "Boolean operands, node references, render-only sources), a slot swap on a material list evaluation builds, "
          "and instancing nested deeper than the check reads refused by name with nothing added",
          Report("parallel-merge-instances.json"), timeout=600,
          variants=WORKER_CHAT_HOST, harness=True),
    Suite("test_blender_parallel_resume.py", BACKGROUND,
          "The worker-done event: a lead idle while its real worker builds is continued once its worker ends, with "
          "the parts not merged into its scene, its row Angelo's; then merges; never during its own turn, after its "
          "Stop, or in Ask",
          Report("parallel-resume.json"), timeout=600,
          variants=WORKER_CHAT_HOST, harness=True),
    Suite("test_blender_parallel_scene_switch.py", BACKGROUND,
          "Selecting a session only changes what is displayed: tile clicks change no job state; another scene in the "
          "window invalidates nothing, workers build and the queue starts, a merge never lands there and the lead's "
          "tile brings its scene back; Restore (also after scenes swapped names, and its Undo after a rename), a "
          "deleted-then-undone scene and two leads keep each chat on its own scene; a staged preview and an approval "
          "survive a look away; only a real load stops the job",
          Report("parallel-scene-switch.json"), timeout=900, needs_opengl=True,
          variants=WORKER_CHAT_HOST, harness=True),   # gpu.init(): S7's preview.
    Suite("test_blender_parallel_restore.py", BACKGROUND,
          "A merged part stays merged through Angelo's Restore (in this scene, mergeable nowhere, a second merge "
          "refused) and an Undo of its merge still takes it out: the merged collection records its part file itself",
          Report("parallel-restore.json"), timeout=300,
          variants=WORKER_CHAT_HOST),
    Suite("test_blender_concurrent_edit.py", BACKGROUND,
          "3,072 bounded lead/worker edits: independent phase manifests, actual mutation overlap, protected "
          "sentinels, merge Undo/Redo and save/reopen; fixed stand-in provider, no paid calls",
          Report("concurrent-edit.json"), timeout=900, serial=True, state_in_qa=True,
          options_env=("ANGELO_CONCURRENT_EDIT_MODE",),
          notes="Mode serial or parallel; missing parallel mutation overlap is incomplete on the hosted variant, "
                "reported and not required on the lanes. Raw headless timings only.",
          variants=WORKER_CHAT_HOST, harness=True),
    Suite("test_blender_parallel_away.py", BACKGROUND,
          "A worker chat keeps working while the lead's script holds Blender's main thread: its calls are answered "
          "during the script, the script completes with its own results, and nothing touches bpy off the main thread",
          Report("parallel-away.json"), timeout=300,
          variants=WORKER_CHAT_HOST, harness=True),
    Suite("test_blender_worker_chat_hosted.py", BACKGROUND,
          "Design A': worker chats hosted in real worker Blenders, played by the stand-in codex through Angelo's "
          "runtime service and relay: dispatch, python consent through the mirror, merge hold and part lease, "
          "scene-switch reopen with resume, pool reuse, a worker crash mid-call, Stop on a busy worker, a consent "
          "revocation",
          Report("worker-chat-hosted.json"), timeout=900, variants=WORKER_CHAT_HOST,
          notes="The lanes variant records skipped: the other worker suites' lanes variants cover that path.",
          harness=True),
    Suite("test_blender_parallel_placement.py", BACKGROUND,
          "How a merge writes each placed root: every rotation form kept, partial keys that would land a copy in "
          "neither pose warned, skews, evaluated and driven roots, a bone child, a part whose worker died; part files "
          "merged through the lead chat, no workers",
          Report("parallel-placement.json"), timeout=300,
          timing_headroom=TimingHeadroom(0.9, 0.418, 0.428, "keys_check_s", "s"),
          variants=WORKER_CHAT_HOST, harness=True),
    Suite("test_blender_session_rail.py", GUI,
          "The session rail and live views with real events: tiles with pictures, switching, orbit, held edits, "
          "framing, inspect, an approval on a tile, back to the main view, a saved file without libraries",
          Report("session-rail.json"), event_simulate=True, timeout=420,
          variants=WORKER_CHAT_HOST, harness=True),
    Suite("test_blender_worker_brief_person.py", GUI,
          "Design A': a real worker started by the lead in Director Mode; its first message is its part, then the "
          "person's own messages (never the lead's reply), shown in the chat area when its tile is clicked",
          Report("worker-brief-person.json"), event_simulate=True, timeout=300, variants=WORKER_CHAT_HOST,
          notes="Stand-in model, no provider or paid call. The lanes variant records skipped: it has no mirror.",
          harness=True),
    Suite("test_blender_worker_approval_lead.py", GUI,
          "Design A': a worker's script approval in Auto shown on its rail tile in Director Mode, answered from the "
          "lead as the benchmark's tester answers it (no chat area drew the card) and by a person's clicks on the "
          "tile and the card; each runs in the worker within seconds",
          Report("worker-approval-lead.json"), event_simulate=True, timeout=420, variants=WORKER_CHAT_HOST,
          notes="Stand-in model, no provider or paid call. The lanes variant records skipped: it has no mirror.",
          harness=True),
    Suite("test_blender_rail_crowd.py", GUI,
          "The rail at 16 workers at 1x and 2x (pages with Main first, hidden counted, one column wide, the wheel "
          "scrolls, a switch shows a hidden worker) and the Main picture as ruled (the scene camera, else the artist's "
          "view when it sees geometry, else framed on the geometry) or empty",
          Report("rail-crowd.json"), event_simulate=True, timeout=300),
    Suite("test_blender_rail_positions.py", GUI,
          "The Sessions panel left, top and bottom and minimized, in Director with its chat and in Manual, with 1, 3 "
          "and 16 workers at 1x and 2x (16 also at 1.5x, 3x, a short view and an open shelf): clear of the headers, "
          "toolbar, sidebar, gizmo, shelf and live-view label; paging, wheel, swipe and +N more; a tile click shows "
          "that worker and changes no job; the round button's place, count, approval mark and restore; both kept in "
          "the preferences",
          Report("rail-positions.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          timeout=1200, notes="Model-free: stand-in workers, no provider, account or network. Saves its isolated profile's "
                "preferences once and reads them back in a new window Angelo, behind, and a background one."),
    Suite("test_blender_window_pixels_gui.py", GUI,
          "The lead's capture (live_view.window_pixels) shows every region as the screen does: 17 editors with their "
          "sidebars and headers, every Properties tab, every Preferences section and the Director top bar, two "
          "captures in a row each, then the agent's own screenshot with stand-in workers on the rail",
          Report("window-pixels-gui.json", require_complete_phase=True), default_chat=True, timeout=600,
          notes="Model-free: stand-in workers, no provider, account or network."),
    Suite("test_blender_parallel_setting.py", GUI,
          "Workers at once on AI Providers with real clicks: Suggested follows the machine, a number sets admission's "
          "count and draws chosen, more than suggested says what it may cost, the start tool keeps its launch count",
          Report("parallel-setting.json"), event_simulate=True, timeout=240,
          variants=WORKER_CHAT_HOST),
    Suite("test_blender_batch.py", BACKGROUND,
          "batch: rows, positions, paths, scatter, units of parts, mirror and variation; copies check, bounds, Undo",
          Report("batch.json")),
    Suite("test_blender_bake_check.py", BACKGROUND,
          "Bake check pictures: the same material at exactly 0, a changed half seen with its worst tile, a larger "
          "source's silhouette, the person's Render Result slot kept, materials untouched, nothing left behind",
          Report("bake-check.json"), timeout=300,
          notes="Cycles on the CPU at the check's own 128 px; no GPU, account or network."),
    Suite("test_blender_scatter.py", BACKGROUND,
          "Scatter with biomes: every rule (slope, height, relative height, mask, keep away, near) held by every "
          "instance on a known terrain, spacing across layers, seeds, density scale, proxy, viewport share, camera "
          "and distance culling, surface unchanged, angelo.scatter's object and node group and its refusals, the six "
          "biome presets",
          Report("scatter.json"), timeout=600,
          notes="No account, network or GPU: Geometry Nodes evaluated in the background."),
    Suite("test_blender_scatter_paint.py", BACKGROUND,
          "Scatter's paint brush by program on two unrelated scenes: strokes on any mesh under them, instances by "
          "weight, aligned and scaled, spacing across painted and procedural points, strength, the same seed, slope "
          "and height limits, Erase by layer and every layer, Smooth, a save and reload, a moved, turned and scaled "
          "system, refusals saying the fix, and timings beside 100,000 painted points",
          Report("scatter-paint.json"), timeout=900,
          notes="No account, network or GPU: Geometry Nodes evaluated in the background."),
    Suite("test_blender_foliage.py", BACKGROUND,
          "Angelo Foliage Studio end-to-end: multi-species palette sync, Paint/Erase/Single/Fill/Select/Reapply "
          "and programmatic angelo.foliage_stroke receipts, Photo-to-Foliage cutout/backlit shader/LODs/confined "
          "library save & re-import, typed foliage_studio & foliage_generate actions, and safety guards",
          marker="ANGELO_FOLIAGE PASS", timeout=300,
          notes="No account, network or GPU: runs inside Angelo background with isolated ANGELO_LIBRARY_DIR."),
    Suite("test_blender_v400_treegen.py", BACKGROUND,
          "Angelo v4.0.0 TreeGen Native Botany end-to-end: 1,837-species catalog search, native C++ Z-up mesh + "
          "Level-0 PBR + wind attributes + parametric LOD1/LOD2 + textured octahedral impostor, geometry-only "
          "texture reuse edit fast path, autumn/stylized repaint, turf/soil & ocean water PBR, .treegen recipe "
          "import, Biome Scatter native upgrade, Foliage Palette/Library handoff, and glTF 2.0 (.glb) export",
          Report("treegen-report.json"), timeout=300,
          notes="No account, network or GPU: runs inside Angelo background with bf_intern_angelo_treegen."),
    Suite("test_blender_scatter_paint_terrains.py", BACKGROUND,
          "Scatter's paint brush on three terrains held out from its development (rough ground, a canyon whose "
          "steep walls a slope limit keeps clear, a turned slab partly under a floating plank), checked from the "
          "terrain itself: points on a surface under the stroke and inside the brush, within the slope limit, "
          "spaced, instanced, and Erase clearing its layer inside the brush",
          Report("scatter-paint-terrains.json"), timeout=600,
          notes="No account, network or GPU: Geometry Nodes evaluated in the background."),
    Suite("test_blender_scatter_ownership.py", BACKGROUND,
          "Scatter wind and Make Editable keep to what they own: Off with a renamed or swapped wind modifier, Off "
          "refused while editable, render visibility kept, switches back to their own modifier, a used holder kept, "
          "a confirmation only for the count shown, edited wind inputs refused, Use Self drivers and rule targets",
          Report("scatter-ownership.json"), timeout=600,
          notes="No account, network or GPU: Geometry Nodes evaluated in the background."),
    Suite("test_blender_card_scope_actions.py", BACKGROUND,
          "Card actions' new objects stay in their own scene when another shares its collections (W-20 r2 MUST-1): "
          "with a Linked Copy scene and a collection linked under two scenes, a scatter system, face markers (a "
          "shared Face Markers collection, another scene's own marker left alone), a decal's and a bake cage's home",
          Report("card-scope-actions.json"), timeout=300,
          notes="No account, network or GPU: data and Geometry Nodes set-up in the background."),
    Suite("test_blender_scatter_rebuild.py", BACKGROUND,
          "Scatter's 2.2.0 fixes: Rebuild Scatter on groups 2.1 built (inputs kept, objects followed through renames "
          "and a name taken over, a deleted dependency, an edited socket, current and newer groups refused with "
          "nothing changed), seeds the integer hash merged placing apart, culling at the frame's sloping planes "
          "with the system and camera scaled, tilted instances within their radius, nested bounds",
          Report("scatter-rebuild.json"), timeout=600,
          notes="No account, network or GPU: Geometry Nodes evaluated in the background. Rebuild's one Undo step "
                "is proven in test_blender_scatter_rebuild_undo and test_blender_scatter_card (the card's button)."),
    Suite("test_blender_scatter_rebuild_undo.py", BACKGROUND,
          "Rebuild Scatter is one Undo step however it runs: invoked with Undo on the active object as Blender's "
          "interface invokes it, and from an approved agent script, one Undo brings the 2.1 group back with its "
          "inputs and a second takes the system away",
          Report("scatter-rebuild-undo.json"), timeout=300, harness=True,
          notes="No account, network or GPU. Undo history started by an explicit push, as the script rollback "
                "suite does; the card's button is proven in test_blender_scatter_card."),
    Suite("test_blender_scatter_rebuild_bindings.py", BACKGROUND,
          "What Rebuild Scatter admits and carries: an edited unlinked value and a muted node refused with nothing "
          "changed, renamed nodes admitted, a driver on another object and a key in an NLA strip re-pathed and still "
          "reading the input, a driver reading a dropped input refused, a rule listing one object twice and a fake "
          "user admitted, more candidate points than allowed refused",
          Report("scatter-rebuild-bindings.json"), timeout=600,
          notes="No account, network or GPU: Geometry Nodes evaluated in the background."),
    Suite("test_blender_scatter_measure.py", BACKGROUND,
          "What Scatter measures: corner slopes of a flat-shaded cube and a face pointing down, the area of a "
          "surface made of 20,001 copies and the cap refusing on it, a Catmull-Rom curve measured where it is drawn, "
          "the clip end culling, and an asset with a render-only modifier kept whole in a render",
          Report("scatter-measure.json"), timeout=600,
          notes="No account, network or GPU: a test render engine reads the render's depsgraph."),
    Suite("test_blender_detail.py", BACKGROUND,
          "Detail Kit: exact quadtree panel counts, faces chosen facing a world direction on a rotated scaled mesh, "
          "selected and by attribute, seeds, refusals; catenary cables against the spec, bundles, chains, draping, "
          "hugging, points as empties, bridged pipes with couplings; the kit's assets; the agent's checks; timings",
          Report("detail.json"), timeout=600,
          timing_headroom=TimingHeadroom(1.0, 0.0047, 0.0051, "warm_over_cold_ms", "ratio"),
          notes="No account, network or GPU: Geometry Nodes evaluated in the background."),
    Suite("test_blender_detail_shapes.py", BACKGROUND,
          "Detail Kit panels on faces that are not rectangles: trapezoids, tapers, skewed, concave, collapsed and "
          "warped quads, triangles and n-gons (each but the warped quad from every corner) stay on their faces; "
          "estimates cover the panels (n-gons excepted); a mixed mesh's unchosen strips never laid out; folded trims split as "
          "Blender draws them; the release film's tapered box",
          Report("detail-shapes.json"), timeout=600,
          notes="No account, network or GPU: Geometry Nodes evaluated in the background."),
    Suite("test_blender_detail_limits.py", BACKGROUND,
          "Detail Kit bounds on held-out shapes: a 512-sided cap, Subdivision Surface above, a second Add Panels "
          "read on what reaches the modifier; the node's own limit under a live edit and an over-limit region; pipe "
          "couplings refused and bounded live; two Selected calls kept apart; a stale Selected mask cleared after a "
          "modifier is re-added under its name or a linked duplicate shares its uid, one a live modifier or linked "
          "copy names kept, and cleanup scans mesh users once; FACING under non-uniform scale; "
          "world metres; long quads as square panels; a concave n-gon; the gap as a distance; linked data, anchors in "
          "another scene and the cables' collection",
          Report("detail-limits.json"), timeout=600,
          notes="No account, network or GPU: Geometry Nodes evaluated in the background."),
    Suite("test_blender_detail_pieces.py", BACKGROUND,
          "Detail Kit fasteners, grilles and cloth on held-out shapes (a turned scaled box, a cylinder, a concave L, "
          "Suzanne, a centimetre import, a mirrored box, a 40 m wall): heads as estimated, seated and flush, each the "
          "asked kind at world size; grilles and cloth as estimated, a box staying closed, depth and puff exact; "
          "world FACING, SELECTED, refusals, the node's limit live, Apply Transform keeping the world shape, the "
          "kit's assets, timings near each limit",
          Report("detail-pieces.json"), timeout=900,
          notes="No account, network or GPU: Geometry Nodes evaluated in the background."),
    Suite("test_blender_detail_frame.py", BACKGROUND,
          "The Detail Kit's frame: frozen at Add (mirrored raises outward, a moved object keeps its detail); Apply "
          "Transform keeping the world shape (rotation and scale, mirrored, Apply All on an import "
          "and far out, an animated parent's child after a frame change; a script's own apply reported, its frame "
          "kept); copied and "
          "linked modifiers taking their object's axes, Duplicate Modifier keeping its frame; records edited by "
          "hand; a worker thread writing nothing",
          Report("detail-frame.json"), timeout=600,
          notes="No account, network or GPU: Geometry Nodes evaluated in the background."),
    Suite("test_blender_detail_evidence.py", BACKGROUND,
          "Blender's own evidence for the Detail Kit's frame: Apply Scale on a flat plane keeping the panels' height "
          "through Undo and Redo (and a wall, an edge-turned plane far out; a data-API apply reported, not followed; "
          "Mesh.transform as an "
          "edit changing no frame); a repeated Copy Modifiers whose axes match the target's saved ones taking its "
          "axes through Undo and Redo (a turned target, a Duplicate, Copy to Selected twice); unrelated bulk moves "
          "reaching no Python",
          Report("detail-evidence.json"), timeout=600,
          notes="No account, network or GPU: Geometry Nodes evaluated in the background."),
    Suite("test_blender_detail_evidence_cases.py", BACKGROUND,
          "The Detail Kit frame kept by Blender beyond one holder: Ctrl+A on users of one mesh (either active; three "
          "turned users of a wall; Isolate Users with a user it would skip refused; different scales), a replaced mesh "
          "then Ctrl+A or a reported script apply, Ctrl+A then a scale, turn or mesh edit checked late, Ctrl+A "
          "followed and a script's apply only reported in both orders, copies from an unenrolled and a linked legacy donor, a copy applied and a duplicate into its name, "
          "nonuniform mesh-only edits, a copied Bevel, a zero-scale apply, Ctrl+A through save, rename, Duplicate "
          "and Append",
          Report("detail-evidence-cases.json"), timeout=600,
          notes="No account, network or GPU: Geometry Nodes evaluated in the background."),
    Suite("test_blender_detail_frame_native.py", BACKGROUND,
          "How far Blender's own frame keeping reaches, per modifier: a copy onto a bare target scaled before any "
          "check (and after a reopen), Ctrl+A then a data-API panels modifier, a copy then a reported script apply, "
          "a (1000, 1, 0.0005) Apply Scale, a location-only Apply",
          Report("detail-frame-native.json"), timeout=480,
          notes="No account, network or GPU: Geometry Nodes evaluated in the background."),
    Suite("test_blender_detail_frame_audit.py", BACKGROUND,
          "The panels frame's boundaries by class: byte-valued, older and fieldless records keeping the live frame "
          "(a linked mesh named as Python names it); Affect Only Origins on every user of a shared mesh and through "
          "a reflection; a script's own apply reported and never followed; group changes keeping or enrolling the "
          "frame, a held raw assignment before Apply Modifier, a copy after an unseen bake; an inadmissible Apply and a degenerate Add "
          "refused first; refused copies finishing CANCELLED; the enable sweep and disable",
          Report("detail-frame-audit.json"), timeout=600,
          notes="No account, network or GPU: Geometry Nodes evaluated in the background."),
    Suite("test_blender_detail_frame_boundaries.py", BACKGROUND,
          "The panels frame at Blender's operation boundaries: Apply Scale on a selected parent and child, a "
          "multi-user Apply that would skip a user refused whole, Affect Only Origins through a lost axis and on "
          "users needing different compensations left alone, pending frames placed before Convert and Visual "
          "Geometry to Objects, copies onto another object type refused",
          Report("detail-frame-boundaries.json"), timeout=600,
          notes="No account, network or GPU: Geometry Nodes evaluated in the background."),
    Suite("test_blender_detail_shared_apply.py", BACKGROUND,
          "A multi-user Apply with panels on the shared mesh: refused when Blender's compensation would move another "
          "user (users turned apart, a flat user's relief, a scale moved onto another axis, a zero Delta Scale axis), "
          "applied when every user keeps its shape (users apart, common and reciprocal parent scales, Keep "
          "Transform parents, Delta Location and Delta Rotation)",
          Report("detail-shared-apply.json"), timeout=600,
          notes="No account, network or GPU: Geometry Nodes evaluated in the background."),
    Suite("test_blender_detail_typed_apply.py", BACKGROUND,
          "The agent applying a paneled object's transform: a typed program refused cleanly (string sockets), the "
          "approved script route keeping the panels' world shape, one Undo and Redo",
          Report("detail-typed-apply.json"), harness=True,
          notes="No account, network or GPU: Geometry Nodes evaluated in the background."),
    Suite("test_blender_detail_card.py", GUI,
          "The Detail Kit card in Director: the + menu > Model row, top faces and many greebles chosen by clicks, "
          "panels on a hull with its geometry unchanged and the view showing them, one Undo, three cables between "
          "two selected poles, every one of the kit's asset groups",
          Report("detail-card.json"), timeout=480, event_simulate=True, default_chat=True,
          notes="No account, network or GPU work beyond the viewport."),
    Suite("test_blender_detail_evidence_gui.py", GUI,
          "The Detail Kit's frame on native edits in Director: panels from the card on a flat deck at scale (1, 1, 2), "
          "Apply Scale keeping their height through a real Ctrl+Z and Ctrl+Shift+Z, Copy Modifiers twice onto a crate "
          "rescaled between (its own axes; Undo and Redo restore each copy's frame), an Apply and a scale made during a G move, an Apply during a view turn delivered by the "
          "retry timer alone, "
          "and a real G drag of 2,000 "
          "unrelated objects timed with the native update query and the Python walk",
          Report("detail-evidence-gui.json"), timeout=480, event_simulate=True, default_chat=True,
          notes="No account, network or GPU work beyond the viewport."),
    Suite("test_blender_detail_pieces_card.py", GUI,
          "The Detail Kit card's Pieces page in Director: the operator's invoke opening it (F3 itself is not driven), "
          "bolts on a crate by clicks (as estimated, geometry unchanged, the view compared with the result card "
          "still shown) and one Ctrl+Z, vent slots on a "
          "turned plate, diamond cloth on a seat's top and New Seed, and the 3D view's redraw time with each kind "
          "near its limit",
          Report("detail-pieces-card.json"), timeout=480, event_simulate=True, default_chat=True,
          notes="No account, network or GPU work beyond the viewport."),
    Suite("test_blender_detail_card_states.py", GUI,
          "The Detail Kit card's other states in Director: no mesh active and one object selected (each says why, "
          "Add off), a refusal in the person's words with nothing added, Add from Edit Mode and from Sculpt Mode, each "
          "then one Ctrl+Z, Arabic, and the interface at 2x and 4x (the card fits its view)",
          Report("detail-card-states.json"), timeout=300, default_chat=True, event_simulate=True,
          notes="No account, network or GPU work beyond the viewport."),
    Suite("test_blender_scatter_card.py", GUI,
          "The Scatter card in Director: the + menu row, a biome's layers filled by Use Selection and by Library "
          "models found and added (hidden in the viewport and renders), Scatter placing every layer on the unchanged "
          "surface, the view showing it, one Undo removing the system and keeping the imports; a group Angelo 2.1 "
          "built rebuilt by Rebuild Scatter and one Undo bringing it back with its inputs",
          Report("scatter-card.json"), timeout=480, event_simulate=True, default_chat=True,
          notes="The Library is a mirror served by the suite (qa_library_mirror); no account or network."),
    Suite("test_blender_scatter_paint_gui.py", GUI,
          "Scatter's paint brush by hand in Director: the + menu opens the card on a system, Paint starts the brush, "
          "a drag paints the first layer on the hill (the view shows it), ] widens it, Tab and a drag paint the next "
          "layer, Ctrl and a drag erase that layer only, Ctrl+Z undoes the erase, one long move paints along the "
          "way, a release outside the view ends the stroke, a held stroke back from outside draws no line across, "
          "Esc ends the brush, a workspace switch ends it too, the surface unchanged",
          Report("scatter-paint-gui.json"), timeout=300, event_simulate=True, default_chat=True,
          notes="No account, network or GPU work beyond the viewport."),
    Suite("test_blender_scatter_wind.py", BACKGROUND,
          "Scatter wind and Make Editable on two unrelated scenes: one asset per point by weight, instances read "
          "from the geometry matching the depsgraph's, wind shown by its own object with no keyframe (sway bounds, "
          "ground points kept, still layers, seeds, only the wind reading the time, Cycles renders the motion), "
          "strength 0 removing it, Make Editable's linked duplicates in their places with their sources, refusals",
          Report("scatter-wind.json"), timeout=900,
          notes="No account, network or GPU: Geometry Nodes and a small Cycles CPU render in the background."),
    Suite("test_blender_scatter_wind_card.py", GUI,
          "The Scatter card on a system in Director: the + menu row, wind by clicks (strength, direction, speed, a "
          "layer's switch), the view swaying between frames, EEVEE and Cycles rendering the same pose, Make "
          "Editable's objects, one Undo bringing the scatter back",
          Report("scatter-wind-card.json"), timeout=600, event_simulate=True, default_chat=True,
          notes="No account or network; EEVEE needs the machine's GPU."),
    Suite("test_blender_anim_layers.py", BACKGROUND,
          "Animation layers: one layer plays as before; Offset adds location, composes quaternions and multiplies "
          "scale; Replace, Add, Subtract and Multiply; mute and solo; keying into the active layer anywhere in the "
          "stack gives the posed values; anchoring; merge down and flatten keep every sampled frame for an object "
          "and bones; the editors' channelbag is the active layer's; save and reload; angelo.anim_layer and its "
          "refusals; evaluation cost of 1 against 4 layers",
          Report("anim-layers.json"), timeout=600,
          notes="No account, network or GPU."),
    Suite("test_blender_anim_layers_heldout.py", BACKGROUND,
          "Animation layers on Blender's own animation test files (held out): an empty layer changes nothing, an "
          "Offset layer adds its share and composes a bone rotation, a key on it gives the pose, merging it down "
          "keeps every sampled frame",
          Report("anim-layers-heldout.json"), timeout=600,
          inputs=("lfs:tests/files/animation", "animation_files"),
          options_env=("ANGELO_QA_ANIMATION_FILES",),
          notes="tests/files/animation (Git LFS); no account, network or GPU."),
    Suite("test_blender_anim_layers_agent.py", BACKGROUND,
          "The agent's anim_layer program kind: the feature guide's example, SET, ACTIVATE, MOVE, MERGE_DOWN, REMOVE, "
          "FLATTEN and ADD on an unanimated object, each one Undo step with its nla layer checks, Redo, refusals",
          Report("anim-layers-agent.json"), timeout=300, notes="No account, network or GPU."),
    Suite("test_blender_anim_layer_rules.py", BACKGROUND,
          "Animation layers' rules before any write: Merge All all or nothing at influence 0 (buttons disabled), a "
          "merge keeping a Cycles layer below on every scene frame and a shorter range refused, one anchor rule, "
          "unique layer names, channel refusals with nothing made, the agent's merge bound, bake and readers with "
          "several layers, the engine preflight's section",
          Report("anim-layer-rules.json"), timeout=300,
          timing_headroom=TimingHeadroom(0.5, 0.000007, 0.000017, "anchor_index_cap_s", "s"),
          notes="No account, network or GPU."),
    Suite("test_blender_anim_layer_writers.py", BACKGROUND,
          "Absolute writers with several layers: AI in-betweens and the bakes read one rule on real layers (one, "
          "muted, empty or keyed above, solo); Extract Root Motion checks every clip before its first write (a "
          "layered and a linked clip refused by name, the first clip unchanged); linked Actions and rest keys",
          Report("anim-layer-writers.json"), timeout=300, notes="No account, network or GPU."),
    Suite("test_blender_anim_layer_audit.py", BACKGROUND,
          "Animation layers' audit classes: a bone rename and an NLA strip read every layer, a scalar key solved "
          "through the stack, only the bottom layer taken whole, merges that would lose keys refused natively and by "
          "the agent, the merged layer's reference invalidated, malformed keys refused, in-between values from "
          "playing layers only, another Action's slot refused",
          Report("anim-layer-audit.json"), timeout=300, notes="No account, network or GPU."),
    Suite("test_blender_anim_layer_anchors.py", BACKGROUND,
          "Animation layers' keys, anchors and merges leave the rest as it played: keys at another frame, a SET "
          "that unmutes, another axis's anchor, a wrapping quaternion anchor refused; a viewport re-key; an empty "
          "merged curve, a discrete value read raw above, a promoted quaternion's four curves; the v14 classes (first "
          "Offset key, full Replace, reachable quarter quaternion, whole-quaternion anchor, refused SET keeps "
          "selection, shown-integer re-key, merge write sets, quaternion sign, whole discrete sum); the v15 classes "
          "(discrete outputs a curve cannot hold refused, a threshold-tipping contribution, a low-influence "
          "quaternion's reach, empty curves, a refused ADD's slot, the agent's key bound); the v16 classes (exact "
          "discrete outputs by the destination curve's own flags, a zero blend, the remembered slot name); the v17 "
          "classes (viewport keying refuses a rotation past reach, replay of written elements only, unflagged "
          "destinations); the v18 classes (refused keys take their anchors out, mirrored scale, whole Offset "
          "quaternion keys, integer keys a curve cannot hold); the v19 classes (viewport keying verified after "
          "writing: locked curves, partial quaternions, rounding writers; the linear scale branch; whole Offset "
          "quaternion merges); the v20 classes (zero influence, exact discrete and quaternion replay, unsolvable "
          "anchors, whole-curve rollback, the agent's fractional anchor, the bottom layer's effective blend); the v21 "
          "and v22 classes (anchors left out where unheld or unreplayed, Only Insert Needed anchors, NLA-remapped "
          "and silent keys, a bottom Offset W key, unsolved active keys, rollback keeps the curve's own modifiers "
          "and drops a writer's, merges' float-neighbour and existing-value candidates, large integers rounded as "
          "the curve rounds)",
          Report("anim-layer-anchors.json"), timeout=300, notes="No account, network or GPU."),
    Suite("test_blender_anim_layer_tasks.py", BACKGROUND,
          "The live eval's anim-layers set without a model: each task fails as its fixture leaves it, passes after "
          "the right edit and fails the close wrong one",
          Report("anim-layer-tasks.json"), timeout=300, notes="No account, network or GPU."),
    Suite("test_blender_look.py", BACKGROUND,
          "Camera look: the natural vignette's cos^4 for two lenses, NOIR without colour, grain by amount and frame, "
          "the look before the compositing output keeping the person's nodes, one look on reapply, drivers without "
          "Python, focus breathing and its refusal on an animated lens, CLEAN restores, angelo.camera_look's refusals",
          Report("look.json"), timeout=600,
          notes="Cycles on the CPU at 96 x 54, one sample: no GPU, account or network."),
    Suite("test_blender_look_owned_only.py", BACKGROUND,
          "Camera look removes only its own pieces: Take Off with no look on (the card's and CLEAN) changes nothing; a "
          "look applied and taken off with breathing off and on keeps the person's focal-length driver, a node of "
          "theirs named as the look's, its group and their bokeh; breathing refuses over their driver; an edited "
          "breathing driver (edited or retargeted), a setting they changed since, a duplicate of the look's node and keys "
          "on it are theirs; a look saved before the marks is still taken off; the look's camera found by identity "
          "(renamed, replaced, deleted) with every 3D view left as it is; another scene's camera and a "
          "compositor without an output refused; the marks survive save and reopen",
          Report("look-owned-only.json"), timeout=300, notes="No render, account or network."),
    Suite("test_blender_look_owned_copies.py", BACKGROUND,
          "Camera look's Take Off through Blender's copies and edits: duplicated camera data and a Copy Settings "
          "scene are not the look's; another active effect holding a copied group; the effect and group a look made "
          "stay; an edited look group, wiring into the node, a retargeted breathing driver and an overlong node name "
          "are kept; the output link comes back live; an output without an input refuses; Take Off with every "
          "camera deleted; reload ambiguity, a copied 2.2.0 record and a non-bare Clean touch nothing",
          Report("look-owned-copies.json"), timeout=300, notes="No render, account or network."),
    Suite("test_blender_look_legacy_camera.py", BACKGROUND,
          "Camera look saved by 2.1.0 (no token, its camera by name), on a file 2.1.0 saved and stripped looks: its "
          "untouched node comes off wherever its camera went (renamed, another camera given, deleted, deleted and "
          "reopened, in another scene) through the card, Clean and the agent's operator; only the given camera with "
          "the recorded name is written (df60630's rule); a new look on another camera is refused; every node the "
          "person changed stays theirs; this version's looks as before",
          Report("look-legacy-camera.json"), timeout=300, notes="No render, account or network."),
    Suite("test_blender_look_owned_review.py", BACKGROUND,
          "Camera look's Take Off, review cases: bare Clean in a reopened scene copy touches nothing; a replaced look "
          "group refuses a reapply; a driver reading the look's lens mark keeps it; an indexed node path keeps the "
          "look's node; its camera present but not given after a reload changes nothing, then with it finishes",
          Report("look-owned-review.json"), timeout=300, notes="No render, account or network."),
    Suite("test_blender_look_driver_scan.py", BACKGROUND,
          "Camera Look's native driver scan against its Python reference: every driver kind (target paths, a "
          "variable without a target, simple, Python and self expressions; objects, camera data, embedded material "
          "and world trees, a light, shape keys) and two-layer, two-slot Actions give identical entries; both scans "
          "and Apply, reapply and Take Off timed on light-sky's 3,000-object fixture",
          Report("look-driver-scan.json"), timeout=300, serial=True, notes="No render, account or network."),
    Suite("test_blender_look_owned_marks.py", BACKGROUND,
          "Camera look's own marks, review cases: an edited lens record stays; a mark keyed through another "
          "datablock stays; a group a duplicated effect shares keeps the look's node; an integer ownership entry and "
          "a group property that was there stay; a ledger entry for a setting the look never writes is not restored",
          Report("look-owned-marks.json"), timeout=300, notes="No render, account or network."),
    Suite("test_blender_sky_light.py", BACKGROUND,
          "Sky and Sun: the pole's shadow opposite four sun azimuths, overcast without a hard shadow, fog fading a far "
          "card, Take Off restoring World, volume range and objects, angelo.sky and its refusals; lights: energy_for "
          "against a sun, Place Light's highlight on the chosen point, a rim light from camera left, solo/off/stops",
          Report("sky-light.json"), timeout=900,
          notes="Cycles on the CPU at 32-128 px, 16-64 samples; scenes built from primitives; no GPU, account or "
                "network."),
    Suite("test_blender_light_rig_owner.py", BACKGROUND,
          "Light Rig's ownership checks through the operator: a nested or sibling custom property, anything the "
          "scene holds (root collection property, line set, keying set path) or an add-on property pointing at a "
          "collection on the light's way, an importer, a background set (chain) and a later role refuse with the "
          "file untouched; another scene's keying set keeps the replaced light across saves; a depsgraph handler "
          "never breaks a replacement; a stale Solo record and a refused Adjust change nothing",
          Report("light-rig-owner.json"), timeout=300,
          notes="No render; scenes built from primitives; no GPU, account or network."),
    Suite("test_blender_light_rig_shadow.py", BACKGROUND,
          "Light Rig against add-on properties named like Blender's own (Collection.users, Scene.name, a marker's "
          "keys, Collection.children_recursive, bpy.data.lights.new): refused, naming it, the file unchanged and no "
          "add-on storage created; a rig that fails part-way puts the whole file back",
          Report("light-rig-shadow.json"), timeout=300,
          notes="No render; scenes built from primitives; no GPU, account or network."),
    Suite("test_blender_light_shared_scenes.py", BACKGROUND,
          "Light Rig and Lights across scenes: a rig role given another light type in a collection both scenes "
          "show or through each scene's own collection keeps the other scene's light; Solo then Unsolo keeps each "
          "light's render and viewport flags apart",
          Report("light-shared-scenes.json"), timeout=300,
          notes="No render; scenes built from primitives; no GPU, account or network."),
    Suite("test_blender_sky_scene_data.py", BACKGROUND,
          "Sky and Sun's scene data: the person's single-user World saved and back after Apply and during a preview, "
          "a scene with no World, Linked and Full Copy applied and taken off in both orders without touching the "
          "other scene, a shared camera's clip end, an undated sky restored on another day, a prerelease mark",
          Report("sky-scene-data.json"), timeout=600,
          notes="No render; saves and reopens .blend files under the QA folder; no GPU, account or network."),
    Suite("test_blender_sky_keys_bound.py", BACKGROUND,
          "Sky and Sun's cost declaration: the worst keyed request (500 keys, 5,000 samples, haze) applied through the "
          "operator to scenes of 2, 2,000 and 20,000 objects, 20 timed trials each after a warm-up; every p95 within "
          "the wrapped operations' turn budget, the growth with the scene reported",
          Report("sky-keys-bound.json"), timeout=1200,
          notes="Timed on whatever machine runs it (every trial reported with the machine); no render, GPU, account "
                "or network."),
    Suite("test_blender_sky_star_keys.py", BACKGROUND,
          "Sky and Sun's star and keys: a red dwarf's tint at the sun's brightness, its disc's light at any size and "
          "its limb darkening at equal flux; a keyed day on the sun's true path with clouds, haze, star and wind keyed, "
          "read back per key, saved, restored, replaced and taken off; a linked copy's key never touching the source",
          Report("sky-star-keys.json"), timeout=900,
          notes="Cycles on the CPU at 32-96 px, 4-32 samples; saves and reopens a .blend under the QA folder; no GPU, "
                "account or network."),
    Suite("test_blender_sky_star_denoise.py", BACKGROUND,
          "A blue star's disc (12,000 K, limb 0.6) through Cycles' denoiser: a small disc (under half a 5x5 box) and a "
          "large one, few samples with Denoise off and on against a many-sample reference; the denoised disc keeps its "
          "light and colour; records light, colour and edge-over-centre ratios (the baseline light-sky's background "
          "bypass proof compares against)",
          Report("sky-star-denoise.json"), timeout=900,
          notes="Cycles on the CPU at 96 px, 16 and 1024 samples, OpenImageDenoise; no GPU, account or network."),
    Suite("test_blender_sky_world_keys.py", BACKGROUND,
          "Which keys on a sky World are Sky and Sun's own: the tree keyed in the sky's own Action (removed by the next "
          "Apply), a person's NODETREE take in the World's Action kept, a person's key or driver on the sky's World "
          "channels or NLA tweak mode refusing Apply before any change, a keyed sky after a still one with the World's "
          "slot unassigned writing whole keys",
          Report("sky-world-keys.json"), timeout=600,
          notes="Nothing rendered (Cycles scenes at 32 px, read as data); no GPU, account or network."),
    Suite("test_blender_sky_star_eevee.py", BACKGROUND,
          "The Sky Texture's star (sun_temperature, limb_darkening) in EEVEE against Cycles: a red dwarf's and a blue "
          "star's sky reddened or blued and as bright by the same factor in both, the disc's limb profile alike for "
          "two coefficients, a new node at the sun's values; a bare Sky Texture in both scattering models by Cycles' "
          "SVM kernel, its OSL shader and EEVEE: the same reddening, the same 800 K sky channel by channel, the "
          "disc's light kept at limb coefficients 0 and 1 below EEVEE's radiance cap",
          Report("sky-star-eevee.json"), timeout=1800, needs_opengl=True,
          notes="EEVEE needs a GPU (its first render on a machine without OpenGL ends Blender): a GPU machine's run. "
                "Cycles must be built with OSL (checked: an OSL-less build would render SVM twice)."),
    Suite("test_blender_sky_scene_edges.py", BACKGROUND,
          "Sky and Sun at the edges: a linked copy's own sky after the source's Take Off, a World picked while the "
          "card is open (a refreshed preview, a file saved with it shown), the scene's own World Override and ID "
          "property, a prerelease camera with no value kept, a camera shortened or nudged by hand, a card opened for "
          "another scene, the wind's driver scene, an artist's group in a sky World, a deleted scene's card",
          Report("sky-scene-edges.json"), timeout=600,
          notes="No render; saves and reopens a .blend file under the QA folder; no GPU, account or network."),
    Suite("test_blender_sky_scene_users.py", BACKGROUND,
          "Sky and Sun and what the person does or another scene uses: a World picked while the sky is on (a copy "
          "of the sky's, another scene's, mid-preview), two scenes sharing a camera, a prerelease Linked Copy, a "
          "hand edit to a large clip end, a haze in the person's collection, an instance, an Object Info node or "
          "a World Override, the card's scene switched, renamed or deleted, node groups per World",
          Report("sky-scene-users.json"), timeout=600,
          notes="No render; saves and reopens a .blend file under the QA folder; no GPU, account or network."),
    Suite("test_blender_sky_light_eevee.py", BACKGROUND,
          "Sky and Sun and the light tools in EEVEE against Cycles: the extracted sun's shadow direction, sunlit "
          "brightness and lit-to-shadow ratio within fixed bands, fog in both, energy_for in EEVEE",
          Report("sky-light-eevee.json"), timeout=900, needs_opengl=True,
          notes="EEVEE needs a GPU (its first render on a machine without OpenGL ends Blender): a GPU machine's run."),
    Suite("test_blender_autofocus.py", BACKGROUND,
          "Camera autofocus: renders with autofocus equal hand focus at Blender's own ray-cast depth in Cycles on "
          "held-out scenes (rolled camera, instance, orthographic, shifted and portrait frames), hidden objects, "
          "hidden instancer surfaces, faces hidden in Edit Mode and the sky, which surfaces take focus under Cycles, "
          "EEVEE and Workbench, animation renders of a walking subject, scrubbing without keys whatever the rack "
          "time, every mode refusing wherever keys or a driver name autofocus (any state), the operator, its "
          "refusals and Undo",
          Report("autofocus.json"), timeout=900,
          notes="Cycles on the CPU at 64 x 36, no GPU: EEVEE's renders are test_blender_autofocus_eevee's; no "
                "account or network. Cost is bench_autofocus_hook.py's, not this suite's."),
    Suite("test_blender_autofocus_bake.py", BACKGROUND,
          "Bake Autofocus: the rack keyed on the named camera as one Undo step, rollbacks on a late failure, each "
          "refusal by its reason with nothing changed, unkeyed edits kept, Build geometry, animated rack time, Time "
          "Remapping and a baked cloth's sub-frames sampled as playback shows them, a baked cache's state kept, and "
          "the native admission's refusals (frame-change handlers, an instanced unbaked cloth, a rigid body world, a "
          "render in progress, frames beyond the scene's limits, autofocus or Focus Distance animated anywhere else); "
          "Key Focus Distance and Bake through the approved runner (the reviewed executor: qa_person)",
          Report("autofocus-bake.json"), timeout=900, harness=True,
          notes="Cycles on the CPU (depths only, one 8 x 8 render to hold the scene); no account or network."),
    Suite("test_blender_autofocus_eevee.py", BACKGROUND,
          "Camera autofocus in EEVEE: on test_blender_autofocus's held-out scenes, renders with autofocus equal hand "
          "focus at the ray-cast depth and differ from a focus elsewhere; animation renders of a walking subject "
          "equal hand-keyed focus frame by frame",
          Report("autofocus-eevee.json"), timeout=600, needs_opengl=True,
          notes="EEVEE at 128 x 72 needs a GPU: skipped, never passed, where the runner is told the machine has "
                "none; no account or network."),
    Suite("test_blender_helpers.py", BACKGROUND,
          "Quick Helpers on held-out shapes, checked geometrically: Set Down touching and not in what is below (a "
          "monkey on a torus, a slope, a stack, a sunk crate, ground below Z 0, modifiers, a parent), Place Origin "
          "keeping geometry and children, Line Up and Distribute by bounds, Mirror Across's live result and copy, Tidy "
          "Mesh closing split meshes, Save Version, collections, the wheel's operators and the typed declarations",
          Report("helpers.json", require_complete_phase=True), timeout=600,
          notes="Background; no GPU, account or network."),
    Suite("test_blender_helpers_review.py", BACKGROUND,
          "Quick Helpers r1 regressions: exact edge contacts, reflected support winding, nested instances, batch "
          "refusals, unchanged origin geometry, fixed alignment targets, keyed mirror copies, scene-local names, "
          "one Undo and modifier sizes read from evaluated world geometry",
          Report("helpers-review.json", require_complete_phase=True), timeout=600,
          notes="Background; writes a local link fixture under the QA folder; no GPU, account or network."),
    Suite("test_blender_helpers_data.py", BACKGROUND,
          "Quick Helpers preserve authored mesh data, reopen remapped versions, preflight collection membership, "
          "restore Solo by identity, and exercise the named guide example and a localized refusal",
          Report("helpers-data.json", require_complete_phase=True), timeout=600,
          notes="Background; writes file and library fixtures under the QA folder; no GPU, account or network."),
    Suite("test_blender_helpers_r2_scene.py", BACKGROUND,
          "Quick Helpers contact at side seams, nested and mixed-winding shells, contact work on fans, ramps and "
          "fragmented lifts, relative and absolute key preservation, Edit Mode Undo, bounds and snapshot checks",
          Report("helpers-r2-scene.json", require_complete_phase=True), timeout=600,
          notes="Background; no GPU, account or network."),
    Suite("test_blender_helpers_r2_data.py", BACKGROUND,
          "Quick Helpers authored edges and corners, all-or-nothing Tidy in both modes, scoped and index-safe "
          "Tidy across large extents and shears, loose-point weld evidence, reopened bakes and collection users",
          Report("helpers-r2-data.json", require_complete_phase=True), timeout=600,
          notes="Background; writes and reopens local bake and version fixtures under the QA folder."),
    Suite("test_blender_helpers_r5.py", BACKGROUND,
          "Quick Helpers exact nonuniform weld cutoffs and rank, sampled shape-key motion across origin changes, "
          "and shell nesting parity and work counts for joined supports",
          Report("helpers-r5.json", require_complete_phase=True,
                 required_checks=("weld_exact_units_review", "weld_tiny_pivot_survives_rounded_zero_stretch",
                                  "relative_partial_pose_refuses", "absolute_partial_pose_refuses",
                                  "shared_shell_keeps_the_solid_chain", "overlapping_solids_share_a_cavity",
                                  "concentric_shell_query_work", "disjoint_shell_query_work")), timeout=600,
          notes="Background; no GPU, account or network."),
    Suite("test_blender_helpers_r7.py", BACKGROUND,
          "Quick Helpers on ordinary inputs the r7–r10 reviews found misread: a 0.09 mm CAD cavity (axis-aligned, "
          "sheared sloped walls, rotated, at the origin and 1 km along Y), skinny CAD triangle contact, a far short "
          "edge and island collapse restoration under scale, Catmull-Rom/masked/linear keys, and Save Version with "
          "save handlers",
          Report("helpers-r7.json", require_complete_phase=True,
                 required_checks=("cad_cavity_is_nested_not_touching", "cad_cavity_seats_on_its_floor",
                                  "cad_cavity_is_nested_not_touching_1km_along_y",
                                  "cad_cavity_seats_on_its_floor_1km_along_y",
                                  "cad_sheared_cavity_is_nested_not_touching",
                                  "cad_sheared_cavity_seats_on_its_floor",
                                  "cad_sheared_cavity_is_nested_not_touching_1km_along_y",
                                  "cad_sheared_cavity_seats_on_its_floor_1km_along_y",
                                  "held_out_rotated_translated_cavity_is_nested",
                                  "held_out_rotated_translated_touching_shells_stay_separate",
                                  "skinny_cad_triangle_touching_solid_is_not_cavity",
                                  "degenerate_triangle_exact_contact_and_gap",
                                  "angled_cad_tube_cavity_fast_and_nested",
                                  "far_short_edge_above_the_cutoff_stays",
                                  "far_island_moved_survivor_and_split_vertex_restore",
                                  "ordinary_catmull_rom_origin_moves",
                                  "masked_relative_key_origin_moves_without_bmesh",
                                  "linear_absolute_segment_uses_own_spread",
                                  "empty_mask_dense_keyed_origin_distinguishes_layers",
                                  "save_version_with_handlers_keeps_original_frame")), timeout=300, serial=True,
          notes="Background; no GPU, account or network."),
    Suite("test_blender_helper_tasks.py", BACKGROUND,
          "The live eval's helpers set is gradable: each task's fixture fails its checks and a reference fix with "
          "Quick Helpers passes them (props resting, an even row, a tidied statue, a mirrored wing)",
          Report("helper-tasks.json", require_complete_phase=True), timeout=300,
          notes="Background; no GPU, account or network."),
    Suite("test_blender_helper_wheel.py", GUI,
          "The Quick Helpers wheel in Director: Shift+Q at the pointer, a flick to Set Down as one Undo step, a tap "
          "then a click into the Origin wheel, a dimmed choice that never runs, Esc, and the + menu row",
          Report("helper-wheel.json", require_complete_phase=True), timeout=420, event_simulate=True, default_chat=True,
          notes="No account or network."),
    Suite("test_blender_helper_wheel_context.py", GUI,
          "Quick Helpers wheel input across editors and two windows, retirement on focus or context loss, "
          "empty-space picking, window-local dispatch, Solo from Local View and cross-layer Edit Mode restoration",
          Report("helper-wheel-context.json", require_complete_phase=True), timeout=240, event_simulate=True,
          default_chat=True, notes="No account or network."),
    Suite("test_blender_helpers_save_version_gui.py", GUI,
          "Quick Helpers Save Version compression and native overwrite confirmation buttons",
          Report("helpers-save-version-gui.json", require_complete_phase=True,
                 required_checks=(
                     "ordinary_ui_save_keeps_both_files_compressed",
                     "missing_config_is_refused_before_any_write",
                     "missing_ocio_subsequent_EXEC_DEFAULT_makes_the_next_version",
                     "missing_config_restored_allows_save_version",
                     "missing_view_cancel_leaves_working_file_and_versions_alone",
                     "missing_view_overwrite_saves_the_working_file_then_its_version",
                     "missing_view_subsequent_INVOKE_DEFAULT_makes_the_next_version",
                     "newer_writer_cancel_leaves_working_file_and_versions_alone",
                     "newer_writer_overwrite_saves_the_working_file_then_its_version",
                     "newer_writer_subsequent_INVOKE_DEFAULT_makes_the_next_version",
                     "file_save_after_a_cancelled_save_version_keeps_no_version",
                     "menu_exec_area_save_after_cancelled_save_version_keeps_no_version",
                     "other_window_save_never_publishes_or_drops_save_version",
                     "save_version_survives_second_window_save_prompt",
                     "save_as_in_other_window_invalidates_stale_overwrite_popup",
                     "two_windows_save_version_prompts_preserve_both_and_cancel_either",
                     "failed_open_keeps_save_version_and_reload_invalidates",
                     "dirty_image_save_version_skips_prompt_and_file_save_still_asks",
                     "restored_scene_save_version_cancel_and_save")), timeout=240, event_simulate=True,
          default_chat=True, notes="Saves only local fixtures under the QA folder. No account or network."),
    Suite("test_blender_gpu_unavailable.py", BACKGROUND,
          "Without a usable GPU (a QA knob makes the context refuse): gpu.init, EEVEE, Workbench, grease pencil over "
          "Cycles, light probe bake and Image.gl_load refuse with one message; preview jobs, a camera-thumbnail save "
          "and render.render INVOKE_DEFAULT end without a crash; Cycles with compositing still writes its image",
          Report("gpu-unavailable.json"), timeout=300,
          variants=(Variant("main_first", (("ANGELO_QA_REFUSE_GPU_CONTEXT", "1"),),
                            "The first GPU start on the main thread"),
                    Variant("thread_first", (("ANGELO_QA_REFUSE_GPU_CONTEXT", "1"),
                                             ("ANGELO_QA_GPU_UNAVAILABLE_ORDER", "thread")),
                            "The first GPU start on a thread, nothing GPU on the main thread before")),
          notes="Runs on every machine, GPU-less builders included; no account or network."),
    Suite("test_blender_plus_menu_glyphs.py", GUI,
          "The + menu's top level and every group's page, captured in the dark and light themes at the normal and a "
          "small interface scale: each destination's own glyph (test_native_plus_menu_glyphs pins no placeholder)",
          Report("plus-menu-glyphs.json", require_complete_phase=True), timeout=480, event_simulate=True,
          default_chat=True, notes="No account or network."),
    Suite("test_blender_card_tips.py", GUI,
          "Tooltips on icon-only card controls: the close x after the rest delay and not before, a secret field's eye, "
          "visible label ink on keyboard focus with the pointer away, a narrow Providers pencil with the pointer "
          "still on it, small scale, Arabic and light theme",
          Report("card-tips.json", require_complete_phase=True), timeout=300, event_simulate=True,
          notes="The ui_kit gallery card in card_host; no account or network."),
    Suite("test_blender_look_card.py", GUI,
          "The Camera Look card in Director: the + menu row on the scene's camera, Anamorphic with Match Exposure "
          "two stops over, one look node, the oval bokeh, film exposure +2 and the camera view's compositor, the view "
          "showing it, Take Off putting everything back, one Undo bringing the look back",
          Report("look-card.json"), timeout=480, event_simulate=True, default_chat=True,
          notes="EEVEE Material Preview in the camera view; no account or network."),
    Suite("test_blender_look_card_scenes.py", GUI,
          "Cards with two main windows on different scenes (card_scene): Camera Look shows where it was opened and "
          "Apply / Take Off change only its scene (refused in a switched window, after Undo too); a renamed camera "
          "is followed; Light list keeps its scene after a switch; Sky applies to its own scene; a decal goes into "
          "its mesh's scene; a card waits for its scene and leaves the queue once it is deleted",
          Report("look-card-scenes.json"), timeout=480, event_simulate=True, default_chat=True,
          options_env=("ANGELO_QA_NEGATIVE",),
          notes="Two main windows; no account or network. ANGELO_QA_NEGATIVE=keystroke_undo: the old no-op Undo."),
    Suite("test_blender_sheet_scroll.py", GUI,
          "Sheets taller than their window scroll (card_kit.turn): on the AI Providers page at a large interface "
          "scale, Add connection with Advanced open on an API-key form and Add a model server with a found model list "
          "scroll to every control by real wheel turns and back, keep each Tab-focused control in view, and keep "
          "their action row reachable by a real click",
          Report("sheet-scroll.json"), timeout=480, event_simulate=True, default_chat=True,
          notes="The Preferences window's AI Providers page; no account or network (Connect with no key saves nothing)."),
    Suite("test_blender_sky_light_card.py", GUI,
          "Sky and Sun, Place Light and Lights in Director: the + menu's Sky and Sun card with Scattered clouds and "
          "Light Haze shown live while it is open, applied, and the camera view changing; reopened, a change closed "
          "with Cancel putting the applied sky back; Place Light from the + menu following the pointer, the wheel "
          "moving it nearer at the same light on the point, a click keeping it with no redo panel; the Lights card "
          "listing it and Solo; one Undo taking the solo back",
          Report("sky-light-card.json"), timeout=600, event_simulate=True, default_chat=True,
          notes="EEVEE Material Preview in the camera view; no account or network.",
          variants=(Variant("en", (), "English"),
                    Variant("de", (("ANGELO_SKY_LIGHT_QA_LANGUAGE", "de_DE"),), "German: the longest labels"),
                    Variant("ar", (("ANGELO_SKY_LIGHT_QA_LANGUAGE", "ar_EG"),), "Arabic: the cards mirror"),
                    Variant("narrow", (), "A narrow 1024 x 700 window", (1024, 700)),
                    Variant("de_narrow", (("ANGELO_SKY_LIGHT_QA_LANGUAGE", "de_DE"),),
                            "German in 1024 x 700: the longest labels where the cards fold or scroll", (1024, 700)),
                    Variant("ar_narrow", (("ANGELO_SKY_LIGHT_QA_LANGUAGE", "ar_EG"),),
                            "Arabic in 1024 x 700: mirrored where the cards fold or scroll", (1024, 700)))),
    Suite("test_blender_sky_star_keys_card.py", GUI,
          "Sky and Sun's Weather, Star and Key at Frame in Director: Partly Cloudy and a red dwarf picked from the "
          "card's lists and shown live, keyed at frame 1; the card reopened at frame 120 on the keyed sky, Storm and "
          "the Sun keyed there; the star and clouds keyed over the frames and frame 1's camera view redder",
          Report("sky-star-keys-card.json"), timeout=600, event_simulate=True, default_chat=True,
          notes="EEVEE Material Preview in the camera view; no account or network.",
          variants=(Variant("en", (), "English"),
                    Variant("narrow", (), "A narrow 1024 x 700 window", (1024, 700)))),
    Suite("test_blender_sky_scene_gui.py", GUI,
          "Sky and Sun's scene data through the card: the person's single-user World saved with the sky on, read by a "
          "fresh process and back with Take Off after reopening; saved during the preview and settled on reopening; "
          "Linked and Full Copy each applied and taken off while the window switches scenes, the source unchanged; "
          "Place Light on the linked copy lighting only the copy",
          Report("sky-scene-gui.json"), timeout=900, event_simulate=True, default_chat=True,
          notes="EEVEE Material Preview in the camera view; saves and reopens .blend files under the QA folder; no "
                "account or network.",
          variants=(Variant("en", (), "English"),
                    Variant("narrow", (), "A narrow 1024 x 700 window", (1024, 700)))),
    Suite("test_blender_autofocus_ui.py", GUI,
          "Camera autofocus as a person reaches it in Director: the + menu row and its dialog on the scene's camera, "
          "Return applying the frame's centre, the focus at the subject's ray-cast depth, the camera view "
          "refocusing, arrow keys stepping frames with the focus following and no keyframe, one Undo",
          Report("autofocus-ui.json"), timeout=480, event_simulate=True, default_chat=True,
          notes="EEVEE rendered in the camera view; no account or network."),
    Suite("test_blender_subdivision_levels.py", BACKGROUND,
          "Subdivision render levels to 6 and adaptive settings: typed fields, the render ceiling, no lock-out, Undo",
          Report("subdivision-levels.json")),
    Suite("test_blender_material_sharing.py", BACKGROUND,
          "material_assign, one material per program and edits for all users: commit, Undo, Redo, rollback, stale state",
          Report("material-sharing.json")),
    Suite("test_blender_undo_unrecorded_change.py", GUI, "Undo and Redo after changes no undo step recorded (data-blocks "
          "added, removed, relinked or linked in from a script or add-on): no crash, the recorded step undone, every "
          "object, collection and view layer consistent, the outliner drawn, a chained Undo still reusing IDs",
          Report("undo-unrecorded-change.json", require_complete_phase=True), event_simulate=True, timeout=1200,
          options_env=("ANGELO_UNDO_CASES", "ANGELO_UNDO_HEAVY_OBJECTS")),   # Per case alone; heavy-scene size.
    Suite("test_blender_rna_none_pointer_params.py", GUI,
          "None for a pointer parameter whose C function dereferences it (fileselect_add, the invoke popups, "
          "collection unlink, keymap matching, pose from action, render engine camera calls, every node type's poll, "
          "UILayout node templates and more) or an omitted pie event raises a TypeError in its own process, never "
          "crashes; None clears an active track or layer group; a slotless pose action applies nothing; each family "
          "with a real value returns",
          Report("fixture/rna-none-pointer-params.json", require_complete_phase=True), timeout=900,
          host_args=("--binary", "{binary}", "--out", "{qa}/fixture"),
          notes="Host-Python driver; one Blender process per case, background or a window (UILayout, node editor)."),
    Suite("test_blender_upstream_fix_guards.py", GUI, "Upstream picks' guards: compositor node and sequencer strip "
          "moves with no active object, Grease Pencil Draw-mode transform of the active object only, Project Edit "
          "with a canvas image that cannot load, then the viewer lock used twenty times",
          Report("upstream-fix-guards.json"), timeout=300),
    Suite("test_blender_compositor_final_render_cache.py", GUI,
          "A new scene (Compositor Cache > Frames on by default): the interactive compositor caches frames 1 and 2 "
          "of a keyframed colour mixed over the render, on the Node Editor backdrop; the tree is changed and "
          "cached again, then the World. A blocking still render of frame 2 and animation renders of frame 1 and "
          "of frames 1-2 must write the current tree over the current render, not the cached frame, to every "
          "Composite output and File Output file",
          Report("compositor-final-render-cache.json"), timeout=300,
          notes="32 x 32 Workbench render and one File Output EXR under the QA folder; no account or network."),
    Suite("test_blender_undo_unrecorded_modes.py", GUI, "Undo and Redo across Edit, Sculpt and Vertex Paint mode "
          "boundaries with changes no undo step recorded: the scene stays consistent after every key",
          Report("undo-unrecorded-modes.json", require_complete_phase=True), event_simulate=True, timeout=420),
    Suite("test_blender_director.py", GUI, "Default Director layout and chat-only Studio tools",
          Report("director-qa.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          harness=True),
    Suite("test_blender_fab_notice_width.py", GUI,
          "At the library's 380 px width, Fab's acceptance and purchase notes are drawn whole in every shipped "
          "language whenever Add to scene or Buy on Fab is offered",
          Report("fab-notice-width.json", require_complete_phase=True), event_simulate=True,
          notes="Stand-in Fab listing state in the real details panel and draw handler; no browser, account or network."),
    Suite("test_blender_disclosure_surfaces.py", GUI,
          "Markup's paid edits, Enable Fast, the Flow run card, AI Render and Photo Drop are offered only with their "
          "whole price, account and effect drawn in view (en, de, ru, ar, ja, th; narrow, short, 2x)",
          Report("disclosure-surfaces.json", require_complete_phase=True), event_simulate=True,
          notes="Stand-in accounts in the real layouts and draw handler; no provider or network."),
    Suite("test_blender_director_reports.py", GUI,
          "Director's top bar shows operator errors and running jobs (the status bar is hidden there), en and ar",
          Report("director-reports.json", require_complete_phase=True), event_simulate=True, default_chat=True),
    Suite("test_blender_director_navigation.py", GUI, "Director passes every viewport navigation, selection and transform input",
          Report("director-navigation.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS,
          notes="Stand-in claude/codex CLIs (fake_provider_cli.py) answer start-up sign-in checks; no account or inference.",
          harness=True),
    Suite("test_blender_update_quit_cancel_gui.py", GUI,
          "Updater-owned delayed quit: invalid descriptor refuses; explicit revoke, rejected preflight, "
          "capsule collection and synchronous requesting screen replacement each release writer and ordinary input",
          Report("update-quit-cancel-gui.json", require_complete_phase=True), event_simulate=True, timeout=60,
          notes="No installer, positive grant, browser, login or provider; actual compiled private updater hook required."),
    Suite("test_blender_change_chip_details.py", GUI,
          "Actual rendered Changes chip mouse click, popup screenshots and Escape preserve fixture scene and chat",
          Report("change-chip-details.json", require_complete_phase=True), event_simulate=True, timeout=120,
          platforms=("darwin",), platform_reason="Reviewed Mac-only isolated native mouse/screenshot fixture; Windows remains separately qualified",
          notes="Structural result only; all39 names, legibility and Escape dismissal require independent review of three saved PNGs. No product callback patches or providers."),
    Suite("test_blender_signin_reconnect.py", GUI,
          "Expired sign-in notice clicks reconnect the exact profile with progress, Cancel and retry; Your team opens its actual owner",
          Report("signin-reconnect.json", require_complete_phase=True), timeout=150,
          event_simulate=True, default_chat=True, platforms=("darwin",),
          platform_reason="Reviewed Mac-only offline fixture; actual Windows UI/account login remain separate",
          notes="Final auth launch/browser intercepted; real owned team loopback listener is canceled without a code, no HTTP/provider call."),
    Suite("test_blender_first_run.py", GUI, "Empty chat connects in one step, then offers example prompts",
          Report("first-run.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          first_launch=True,
          platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS,
          notes="Stand-in claude/codex CLIs (fake_provider_cli.py); no browser, account, network or inference."),
    Suite("test_blender_chat_toggle.py", GUI,
          "The top bar's show/hide chat toggle and Ctrl+Option+N: hide, show with the draft, Show/Hide twice keeps "
          "the 3D view at UI scale 1 and 2, pop-out, Director",
          Report("chat-toggle.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          notes="Real default startup and simulated keys; no CLI, account, network or inference."),
    Suite("test_blender_mode_basics.py", GUI,
          "Every mode's basics: Director keeps Blender's menus, Save and Undo keys in both modes, the Chat button in "
          "both modes, the chat following workspace tabs",
          Report("mode-basics.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          notes="Real default startup and simulated keys; saves a temporary .blend; no CLI, account, network or inference."),
    Suite("test_blender_chat_launcher.py", GUI,
          "Angelo in the 3D view's corner while the chat is hidden: placement and pixels, tooltip, click opens the chat, "
          "scene clicks pass, Director, Manual, another tab, UI scale 2 (a click docks the chat there), Reduce Motion, "
          "draw cost, an editor type change moving it with the watch stopped",
          Report("chat-launcher.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          notes="Real default startup and simulated input; no CLI, account, network or inference."),
    Suite("test_blender_feedback_gui.py", GUI,
          "Feedback in Director: the + menu's Report a bug / Request a feature rows (real clicks) and Help's entries "
          "open the feedback form with the details in the link's fragment; About has no donation link; Japanese",
          Report("feedback-gui.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          notes="Real default startup and simulated input; the opened link is recorded, no browser, account or network."),
    Suite("test_blender_plus_menu_fold.py", GUI,
          "The chat bar's + menu in Director: every feature in view with nothing scrolled, drawn in English, German, "
          "Japanese and Swedish, and laid out with the app's fonts at 1440x875, 1280x775 and 1024x700 windows and larger "
          "interface scales in all 21 languages; a small window collapses sections into tiles that open as pages",
          Report("plus-menu-fold.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          variants=PLUS_MENU_SCALED,
          notes="Real default startup and simulated input; drawn at each variant's window (checked), and also laid out "
                "by the draw's own code for both sizes from that window's chat proportions (1.0.8)."),
    Suite("test_blender_chat_hit_scale.py", GUI,
          "The chat draws, hit-tests and is clicked in one place at chat scales 1.0, 1.5 and 2.0 and right to left: "
          "real clicks where qa_hit puts the + button and a group tile open them, and the + menu's drawn edges are "
          "where qa_hit puts its popup_rect",
          Report("chat-hit-scale.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          notes="Real default startup and simulated input; each pass sets Resolution Scale from what the display adds "
                "(2.1.0: the mapping every GUI suite clicks through, test_native_qa_hit)."),
    Suite("test_blender_plus_menu_audit.py", GUI,
          "Every state of the chat bar's + menu in Director, captured and checked in English, German, Japanese, "
          "Swedish and Arabic: the top level, keyboard focus, every group's page scrolled to its top, middle and end, "
          "a chosen base mesh with its fit toggle, search with and without results, a one-column chat",
          Report("plus-menu-audit.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          variants=PLUS_MENU_WINDOWS, timeout=400,
          notes="No text crosses from one band of the menu into another (qa_plus_menu.crossings); captures are for "
                "people to look at (1.0.8 audit after two menu defects reached cuts)."),
    Suite("test_blender_studio_discoverability.py", GUI,
          "Media Studio from Director's Studio button (real clicks, own window, layout kept), the Angelo menu in Manual "
          "mode, and the welcome's card (fits in English, German and French; a click opens it)",
          Report("studio-discoverability.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          notes="Real default startup and simulated input; no CLI, account, network or inference."),
    Suite("test_blender_studio_tabs.py", GUI,
          "Manual's Media Studio and Generation Flows tabs: added once in order, Studio and Flows switch to them and "
          "back (pixels: full area, no stock header, the Flows start page), the strip in en/de at scale 1 and 2, and a "
          "deleted tab stays deleted after the file is saved and opened again",
          Report("studio-tabs.json", require_complete_phase=True), timeout=360, event_simulate=True,
          default_chat=True, notes="Real default startup and simulated input; no CLI, account, network or inference."),
    Suite("test_blender_workspace_stored_layout.py", GUI,
          "A switch applied before a duplicated workspace's own never takes the copy's stored layout: the window ends "
          "on the copy's own screen and the original keeps its screens (a build without the guard crashes here)",
          Report("workspace-stored-layout.json", require_complete_phase=True), timeout=120,
          notes="Real default startup; no input, CLI, account, network or inference."),
    Suite("test_blender_first_launch_tabs.py", GUI,
          "A fresh profile's first launch: the setup card and the welcome show with no tab built under them; Manual's "
          "Media Studio and Generation Flows tabs appear filled once they close, the window in Director with its "
          "chat; a build that stops part-way rolls back and is built at the next quiet moment",
          Report("first-launch-tabs.json", require_complete_phase=True), timeout=300, event_simulate=True,
          default_chat=True, first_launch=True,
          notes="Real first launch (splash, setup card, welcome) and simulated input; no CLI, account, network or "
                "inference."),
    Suite("test_blender_studio_mode_switch.py", GUI,
          "A Media Studio window keeps its tab, draft and references across Director/Manual switches and a mid-session "
          "tab build (Blender shows it a copied area); a closed and reopened Studio starts fresh; nothing carries "
          "across a file load",
          Report("studio-mode-switch.json", require_complete_phase=True), timeout=260,
          notes="Real app; Studio state set through Studio's own click and attach. No account, network or inference.",
          harness=True),
    Suite("test_blender_tab_build_keeps_mode.py", GUI,
          "A file opened while Manual's tab build runs (the same file with Load UI off, a copy saved mid-build "
          "opened with its layout, and Load UI off with Director rebuilt at once) never moves the window to another "
          "tab or a sculpt out of Sculpt Mode, removes no workspace Angelo did not make, leaves no marked copy, and "
          "builds the tabs in the sculpt's mode with no screen left without users",
          Report("tab-build-keeps-mode.json", require_complete_phase=True), timeout=440, default_chat=True,
          notes="Real default startup; no input, CLI, account, network or inference. A test hold keeps the build on "
                "its half-made tab for a moment (timing only)."),
    Suite("test_blender_idle_redraw.py", GUI,
          "Left alone, the app redraws nothing: no region of the window is drawn in ten seconds with nobody touching "
          "it, on Director, Layout, Media Studio and Generation Flows; every area is counted when asked to draw, so "
          "zero is a window that was not drawn",
          Report("idle-redraw.json", require_complete_phase=True), timeout=360, default_chat=True, serial=True,
          notes="Real default startup; no input, CLI, account, network or inference. A draw handler on every editor "
                "and region type counts the draws, from the moment Angelo's start-up is over (the Media Studio asset "
                "library's first sync included) and each tab has come to rest. Serial: it needs the display to itself. "
                "The window system draws a window too, and on a display without a compositor (Xvfb) a window that "
                "covers this one and leaves makes all of it draw again: beside other suites it failed 5 of 5 on "
                "Linux. A second runner on the same display does the same; give each its own."),
    Suite("test_blender_scissor_host.py", GUI,
          "In the chat's region and the 3D view, a draw callback's scissor is Blender's again after the add-on draws: "
          "gpu.state.scissor_test_get and color_mask_get report what the setters set, Blender's region contract "
          "agrees with them, an empty clip writes neither colour nor depth, and after a host the rectangle, the "
          "test and both write masks are exactly as found",
          Report("scissor-host.json", require_complete_phase=True), timeout=240, default_chat=True,
          notes="Real default startup; no input, CLI, account, network or inference. Draw handlers of its own."),
    Suite("test_blender_stale_frames.py", GUI,
          "The stale-frame watch (qa_stale_frames) reports a rested region whose redraw shows another picture, and "
          "only that: silent while the chat rests, one report with both pictures for a change nothing asked a redraw "
          "for, none for a change that asked",
          Report("stale-frames-proof.json", require_complete_phase=True), timeout=240, default_chat=True,
          notes="Real default startup; no input, CLI, account, network or inference. The changed state is a square "
                "the suite itself draws in the chat."),
    Suite("test_blender_tools_wait_for_tab_build.py", GUI,
          "Tool calls that land while Manual's tab build runs (at start-up, and a 1.0.4 file opened mid-session) are "
          "held by the GUI pump until the build ends, then each runs exactly once, in order, under the cap, no crash",
          Report("tools-wait-for-tab-build.json", require_complete_phase=True), timeout=240,
          notes="Real app and UI pump; the call is requested on the chat's controller as the build starts. No "
                "account, network or inference."),
    Suite("test_blender_welcome_slides.py", GUI,
          "The welcome's feature slideshow: every slide drawn, translated and fitting in English, Arabic, German and "
          "Russian, and at UI scale 2; arrows, dots, Left/Right, auto-advance, hover hold and pill tooltips; each pill "
          "opens its feature by a real click through the shared openers, in Director and Manual",
          Report("welcome-slides.json", require_complete_phase=True), timeout=300, event_simulate=True,
          default_chat=True, notes="Real default startup and simulated input; no CLI, account, network or inference."),
    Suite("test_blender_top_bar_permanence.py", GUI,
          "Studio and Flows are permanent top-bar buttons: present and visible by pixels in Director and three Manual "
          "tabs, at UI scale 1 and 2, in English, German and Russian; a real click opens Media Studio and the Flows rows; "
          "the Asset Browser's pills at three widths never cover Blender's header (with/without captures)",
          Report("top-bar-permanence.json", require_complete_phase=True), timeout=480, event_simulate=True,
          default_chat=True, notes="Real default startup and simulated input; no CLI, account, network or inference."),
    Suite("test_blender_workspace_tabs.py", GUI,
          "Manual's workspace tabs never cut a word: the tabs that fit whole, the active one (shortened, or behind '+N' "
          "where even that has no room), the rest behind a '+N' at the row's end (template_ID_tabs), in English, German "
          "and Arabic at scale 1 and English at 2 to 4; Studio and Flows labelled at 1; the right side's model holds "
          "it as drawn; only the right side growing folds the menus on that draw; a real click on '+N' switches to a "
          "hidden workspace, then drawn. w1024: at 4 the row is cut and panning the header reaches its end",
          Report("workspace-tabs.json", require_complete_phase=True), timeout=300, event_simulate=True,
          default_chat=True, variants=(Variant("default", (), "The window Angelo opens by default"),
                                       Variant("w1024", (("ANGELO_TABS_SMALL", "1"),),
                                               "A 1024 x 700 window at Resolution Scale 3 and 4", (1024, 700))),
          notes="Real default startup and simulated input; no CLI, account, network or inference."),
    Suite("test_blender_asset_shelf_add.py", GUI,
          "The Media Studio and Generation Flows pills on the sculpt and texture paint shelves at UI scale 1 and 2, "
          "English and German: before/after "
          "pixels, tooltip, a real click opens Media Studio on the 3D or Image tab (read from its window)",
          Report("asset-shelf-add.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          notes="Real default startup and simulated input; no CLI, account, network or inference."),
    Suite("test_blender_essentials.py", GUI,
          "Actual native executor: seven explicitly synthetic effect modes with dirty vertex/property/camera/light "
          "preimages, one Undo, same-Main sequential imports and final saved-copy readback; "
          "distinct real bundled Essentials modifier import, "
          "Undo/Redo, Stop, stale targets and save/reopen without source files",
          Report("essentials.json", require_complete_phase=True), timeout=300,
          options_env=("ANGELO_QA_ESSENTIALS_ONLINE",),
          notes="Requires the complete actual native asset owner; an unavailable owner is blocked, never PASS. "
                "Synthetic generic-effect fixtures are not official catalog/acquisition proof. "
                "Isolated profile; offline by default, no account or inference. Explicit online option additionally "
                "tests the public Blender catalog, on-demand downloads, cache reuse and offline reuse."),
    Suite("test_blender_fab_profile_retirement.py", BACKGROUND,
          "Checked Fab profile purges retire both directory holds on a worker. Measures filesystem, link counts "
          "and descriptor lookup outcomes. Covers allocation registration refusal and Disconnect recovery, moved "
          "and replacement name refusals, the confinement gate, uncertain close, metadata-only Disconnect retry, "
          "a failed open closed at once, and a busy then free cold resume of a kept sign-in.",
          Report("fab-profile-retirement.json", require_complete_phase=True), timeout=120,
          platforms=("darwin", "linux"),
          platform_reason="POSIX profile lease and native directory descriptor retirement (Windows keeps file IDs).",
          notes="Synthetic profile trees only. No browser, account or network. The native close-error witness "
                "requires a WITH_GTESTS binary."),
    Suite("test_blender_fab_formats.py", GUI,
          "Every Fab format after its download, in the default window: content check and the sandboxed converter on a "
          "worker while the main thread ticks, the native append of the clean .blend (FBX, OBJ, glTF, USD, .blend "
          "models; a texture set on the selected cube and in the asset library), packed textures, no Text block or "
          "Python driver, one Undo, a reused conversion on the second add, times and a screenshot per format",
          Report("fab-formats.json", require_complete_phase=True), timeout=900, default_chat=True,
          options_env=("ANGELO_QA_FAB_SAMPLES",),
          notes="Samples generated by Blender's own exporters in a background Angelo; ANGELO_QA_FAB_SAMPLES adds real "
                "Fab downloads (local files). No Fab account, browser or network: the download itself is not tested."),
    Suite("test_blender_library.py", GUI,
          "The Angelo Library in Director against a loopback mirror: the search pill, typed search, a real drag of a "
          "model onto the ground (standing, with provenance), a timed warm-cache drop, a material dropped on the cube, "
          "an HDRI as the world shown in the view, Undo, credits, the docked browser, and main-thread smoothness while "
          "60 thumbnails stream in",
          Report("library.json", require_complete_phase=True), timeout=600, event_simulate=True, default_chat=True,
          notes="Real default startup and simulated input; a loopback library mirror in-process; no CLI, account, "
                "network or inference."),
    Suite("test_blender_media_shelf.py", GUI,
          "Object mode's Asset Shelf of models and materials: stock has none (before), shown by default (after) with "
          "its pills, a fixture library's model tile, drag a model into the scene, drop a material on the cube, the "
          "Angelo Media Studio tab offered, Show my assets on it, the open/closed choice remembered",
          Report("media-shelf.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          notes="Real default startup and simulated input; writes a fixture asset library in its QA folder; no CLI, "
                "account, network or inference."),
    Suite("test_blender_shelf_empty.py", GUI,
          "Angelo Media Studio's empty shelf: none on an empty Current File shelf, Show my assets lands on the "
          "library's tab, the message and a teal Generate in Media Studio in English, German, Japanese and Arabic at UI scale 1 (English and German at 2) "
          "(narrow: message dropped, button kept), Blender's hint only in Current File, a real click opens "
          "Media Studio on 3D, a new library item lists "
          "through the library's refresh and the state goes (1.0.5 binary only)",
          Report("shelf-empty.json", require_complete_phase=True), event_simulate=True, default_chat=True, timeout=480,
          notes="Real default startup and simulated input; writes one fixture model into the fresh profile's Media "
                "Studio library folder; no CLI, account, network or inference. Japanese and Arabic at UI scale 1 "
                "too, and a 1024 x 700 window (uiux CW-5: every empty state at small windows).",
          variants=(Variant("default", (), "The default window"),
                    Variant("small", (), "A 1024 x 700 window", (1024, 700)))),
    Suite("test_blender_engine_setup.py", GUI,
          "A render engine add-on a vendor's installer put in Blender's add-ons folder (a stand-in, no Blender) is "
          "offered in Director's engine dropdown under its own name; clicking it links it into Angelo, turns it on "
          "and makes its engine the scene's; F12 renders through it; the corner card asks for the vendor's sign-in, "
          "calls the add-on's own operator, then says it is ready with its edition",
          Report("engine-setup.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          notes="Real default startup and simulated input; a tiny render; links one stand-in add-on into the fresh "
                "profile's add-ons folder and removes it; no CLI, account, network or inference."),
    Suite("test_blender_installed_engines.py", GUI,
          "A person's render engine add-on (a stand-in outside the shipped scripts) is listed in Director's engine "
          "dropdown after Blender's own, under its own name; choosing it sets the scene's engine and F12 renders "
          "through it; a render job names it as extension code; the settings read lists it; Auto asks before a "
          "program sets it (not Cycles); disabling the add-on removes it from the dropdown",
          Report("installed-engines.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          notes="Real default startup and simulated input; a tiny render; no CLI, account, network or inference."),
    Suite("test_blender_render_engines.py", GUI,
          "Director's engine button opens Angelo's dropdown (EEVEE, Cycles Preview and Final, AI render) with a tile on "
          "every row; Cycles Final lands on the GPU and a real render runs there; the Render menu lists Render Engine "
          "and AI Render; the AI render card composes with the remembered style, builds the flow and captures the "
          "camera, refuses an unconnected account, and with a stand-in run moves to the corner and opens Media Studio",
          Report("render-engines.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          notes="Real default startup and simulated input; one small Cycles render; no CLI, account, network or "
                "inference (the card's run is a stand-in).", harness=True),
    Suite("test_blender_render_region.py", GUI,
          "A region rendered over the last render from the render window's pill: the drag hint, the last render kept on "
          "screen while the region renders, the applied card, every pass outside the region bit-identical, Revert "
          "bit-identical to the full render, a stopped render keeps the last render; the + menu and the Render menu list it",
          Report("render-region.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          timeout=420, notes="Real default startup and simulated input; small Cycles renders; no account, "
                             "network or inference."),
    Suite("test_blender_render_region_perf.py", GUI,
          "Region render performance: full F12 renders (Cycles, EEVEE), Director and render-window redraws, a region "
          "of 20% rendered over the last render, and the agent's RENDER_REGION job, each with a warm-up and N timed runs",
          Report("render-region-bench.json", require_complete_phase=True), default_chat=True, serial=True, timeout=1800,
          extra_args=("--log", "render.region", "--log-level", "debug"),
          options_env=("ANGELO_RR_BENCH_VARIANT", "ANGELO_RR_BENCH_REPS"),
          notes="A measurement, not a check: run it on a quiet machine, alternating binaries (A B A B). Cycles on the "
                "GPU when the machine has one."),
    Suite("test_blender_render_region_pixels.py", BACKGROUND,
          "Region renders over the last render in Cycles and EEVEE on three unrelated scenes: every pass outside the "
          "region bit-identical, the edge seam measured, revert and reapply bit-identical, render slots kept, the "
          "scene's render region settings restored",
          Report("render-region-pixels.json"), timeout=900, needs_opengl=True,
          notes="Native operator only; small frames and few samples; no account or network. Its EEVEE cases need a "
                "GPU (EEVEE's first render on a machine without OpenGL ends Blender), so it runs on a GPU machine."),
    Suite("test_blender_flow_menu.py", GUI,
          "Director's Flows and a flow's Add step open Angelo's own popup, read from pixels (CARD panel, a tile only "
          "where a glyph is), never Blender's dropdown or node Add menu; a template row opens its flow, the bar names "
          "it with its step count and links back to Media Studio, the Text row adds a Text step, Run all reaches "
          "flow_run, the Media Studio pill opens it",
          Report("flow-menu.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          notes="Real default startup and simulated input; no CLI, account, network or inference."),
    Suite("test_blender_flow_start.py", GUI,
          "The start page with no flow open, in English, German, Japanese and Arabic: Director's flow window and Manual's Generation "
          "Flows tab title it Generation Flows with the whole Flows why line under it (translated, never cut, its "
          "pixels where drawn, mirrored in Arabic) and the Flows popup's rows, each shown or counted",
          Report("flow-start.json", require_complete_phase=True), timeout=420, event_simulate=True,
          default_chat=True, notes="Real default startup; no CLI, account, network or inference. German and "
                                   "Japanese too, and a 1024 x 700 window (uiux CW-5).",
          variants=(Variant("default", (), "The default window"),
                    Variant("small", (), "A 1024 x 700 window", (1024, 700)))),
    Suite("test_blender_studio_library_cards.py", GUI,
          "Media Studio's library row asks in centred Angelo cards (review L1-L4): Turn off (destructive while it "
          "deletes, teal when it keeps the copies), the Off row with its kept size, Free up space (says Media Studio "
          "keeps everything), the question after removing the library in Preferences, Turn off in de and ar",
          Report("studio-library-cards.json", require_complete_phase=True), timeout=300, event_simulate=True,
          default_chat=True, notes="Real default startup; seeds two library copies in its isolated state folder; no "
                                   "CLI, account, network or inference."),
    Suite("test_blender_studio_palette.py", GUI,
          "Media Studio in the shared tokens: both tabs, empty and populated, English and German at UI scale 1 and 2, "
          "the Light theme; no violet left, readable text (contrast 4.5), before (violet) and after captures",
          Report("studio-palette.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          notes="Real default startup; imports three generated fixture images into Media Studio's library in its "
                "isolated state folder; no CLI, account, network or inference."),
    Suite("test_blender_shelf_preview_race.py", GUI,
          "An asset library added (every library re-listed) just before each of four brush shelves first shows, from "
          "a cold preview cache: no crash (PreviewLoadJob use-after-free), the main thread's longest stall per attempt",
          Report("shelf-preview-race.json", require_complete_phase=True), timeout=300, event_simulate=True,
          default_chat=True, notes="Real default startup; adds empty asset library folders in its QA folder to its "
                                   "isolated Preferences; no CLI, account, network or inference."),
    Suite("test_blender_studio_workflows.py", GUI,
          "Media Studio's Workflows tab: opened on its tab (open_media_studio WORKFLOW, the chat bar's + menu row; own "
          "window, layout kept), Character in parts from input to review stop to placed parts (Place from the Studio "
          "window, Undo), declined approvals run nothing, Edit in Generation Flow, Runs",
          Report("studio-workflows.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          options_env=("ANGELO_QA_CHARACTER", "ANGELO_QA_SHEET", "ANGELO_QA_PARTS", "ANGELO_QA_GROUNDING"),
          notes="Fixture accounts; the paid steps are stood in by library outputs with their input keys. No provider "
                "call, network or credit. ANGELO_QA_CHARACTER / _SHEET / _PARTS swap in real pictures and models.",
          variants=(Variant("default", (), "A Meshy account: the parts role takes its preferred model"),
                    Variant("tripo", (("ANGELO_WORKFLOWS_QA_3D", "TRIPO"),),
                            "A Tripo account, which the parts role does not prefer: it falls back to Tripo's model"),
                    Variant("both", (("ANGELO_WORKFLOWS_QA_3D", "TRIPO,MESHY"),),
                            "Tripo and Meshy: the role's preference wins over the registry order across accounts"))),
    Suite("test_blender_chat_hint.py", GUI,
          "The one-time show/hide chat hint and the labelled Chat toggle: first Manual, its buttons, Close Area, Director",
          Report("chat-hint.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          notes="Real default startup, simulated clicks and keys; no CLI, account, network or inference."),
    Suite("test_blender_card_rtl_corner_gui.py", GUI,
          "A corner card stands in the same corner in English and Arabic (and Arabic narrow), clear of the toolbar, "
          "sidebar, Adjust Last Operation and the shelf's pills; an aimed click where it is drawn grants",
          Report("card-rtl-corner-gui.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          notes="Real default startup and simulated clicks; no CLI, account, network or inference."),
    Suite("test_blender_region_overlap_gui.py", GUI,
          "Region.is_overlapping matches ED_region_is_overlap for every region: transparent and opaque 3D View "
          "header, Region Overlap off",
          Report("region-overlap-gui.json", require_complete_phase=True), default_chat=True,
          notes="Real default startup; theme and preference changes only, never saved; no CLI, account or network."),
    Suite("test_blender_director_shortcut.py", GUI,
          "Ctrl+Option+M switches Director over every editor; Ctrl+Option+D over the 3D view; Blender's Ctrl+Alt+D elsewhere",
          Report("director-shortcut.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          timeout=600, notes="Real default startup and simulated keys; no CLI, account, network or inference."),
    Suite("test_blender_learn_cards.py", GUI,
          "Learn mode's how-to card in the real chat: a real click opens a typed step's card (the command's name, a "
          "key cap, where it is, settings, needs); the + menu's Learn link opens the Learn card, whose switch turns "
          "Teach me as you work on for the chat; the latest request's steps then open by themselves; Japanese and Arabic",
          Report("learn-cards.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          timeout=300, notes="Real default startup and simulated input; rows written as a finished request leaves "
                             "them; no CLI, account, network or inference."),
    Suite("test_blender_learn_routes.py", GUI,
          "Learn mode's hand routes in the running app: every command, menu, choice and setting exists; the keys "
          "shown are Blender's own answer in the default and Industry Compatible key configurations and after a "
          "rebinding; labels follow the language; one card's cost",
          Report("learn-routes.json", require_complete_phase=True), default_chat=True, timeout=300,
          notes="Real default startup; no simulated input, CLI, account, network or inference."),
    Suite("test_blender_autosave_passive_modals.py", GUI,
          "Auto Save writes with the chat open (its handler and other passive modals) and still waits for a real "
          "modal tool, writing as soon as it ends",
          Report("autosave-passive-modals.json", require_complete_phase=True), event_simulate=True,
          default_chat=True, timeout=480,
          notes="Real default startup, Auto Save at one minute, Add Cube edits and simulated events; about 2.5 min "
                "of waiting for the timer. No CLI, account, network or inference."),
    Suite("test_blender_chat_welcome_fit_gui.py", GUI,
          "The empty chat's welcome fits between the composer and the header: the connect welcome, the choose-model "
          "card and the connected examples with the token row, in English, German, Japanese and Arabic, each "
          "under the header with its hits in its room",
          Report("chat-welcome-fit.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          timeout=300, platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS,
          notes="uiux CW-5. Stand-in claude CLI (fake_provider_cli.py) with one model; no browser, account, network "
                "or inference.",
          variants=(Variant("default", (), "The default window"),
                    Variant("small", (), "A 1024 x 700 window", (1024, 700)),
                    Variant("smaller", (), "A 1024 x 600 window", (1024, 600)),
                    Variant("s2", (("ANGELO_WELCOME_FIT_SCALE", "2"),), "The default window at Resolution Scale 2"),
                    Variant("small_s2", (("ANGELO_WELCOME_FIT_SCALE", "2"),), "A 1024 x 700 window at Resolution Scale 2",
                            (1024, 700)),
                    # Review W-S1: at 3 and 4 the composer took the welcome's room; the Connect options must show.
                    Variant("small_s3", (("ANGELO_WELCOME_FIT_SCALE", "3"),), "A 1024 x 700 window at Resolution Scale 3",
                            (1024, 700)),
                    Variant("small_s4", (("ANGELO_WELCOME_FIT_SCALE", "4"),), "A 1024 x 700 window at Resolution Scale 4",
                            (1024, 700)))),
    Suite("test_blender_chat_start_states.py", GUI,
          "A chat that looks ready never has a dead click: first launch, connected elsewhere, every no-model state",
          Report("chat-start-states.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          first_launch=True,
          platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS,
          notes="Stand-in claude CLI (fake_provider_cli.py) signed in on the sandbox's computer; no browser, account, "
                "network or inference."),
    Suite("test_blender_settings_import.py", GUI,
          "A Blender user's settings come over: setup card, File > Defaults import and undo, a broken add-on",
          Report("fixture/settings-import.json"), marker="ANGELO_SETTINGS_IMPORT_OK", timeout=1500,
          event_simulate=True, host_args=("--binary", "{binary}", "--out", "{qa}/fixture"),
          platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS + " Windows' profile folders cannot be "
          "redirected to a sandbox (known-folder APIs), and this suite must find Blender's folder in one.",
          options_env=("ANGELO_QA_STOCK_BLENDER",),
          notes="Host-Python driver with HOME-style isolation only (no BLENDER_USER_* variable), like "
                "test_blender_app_identity: Angelo finds a sandboxed stock-Blender folder. ANGELO_QA_STOCK_BLENDER "
                "names a stock Blender to build that folder with (default: the Angelo binary, its start-up off)."),
    Suite("test_blender_first_launch_frames.py", GUI,
          "No Blender form at first launch: splash frames warm and cold, a .blend opened, second launch, Help splash, "
          "the Look control, automation's opt-out, the add-on turned off, a failed start, the showcase caption "
          "never partly beneath the setup card (a narrow window, German, Arabic)",
          Report("fixture/first-launch-frames.json"), marker="ANGELO_FIRST_LAUNCH_FRAMES_OK", timeout=1200,
          event_simulate=True, host_args=("--binary", "{binary}", "--out", "{qa}/fixture"),
          notes="Host-Python driver: ten window processes, each with its own sandboxed profile (BLENDER_USER_* and "
                "HOME inside the QA folder), no provider CLI on PATH, --offline-mode; the showcase stays on."),
    Suite("test_blender_prefs_and_quit.py", GUI,
          "Factory/saved/template preferences keep Angelo's chat and connections; a quit passes the welcome and cards",
          Report("fixture/prefs-and-quit.json"), marker="ANGELO_PREFS_AND_QUIT_OK", timeout=900, event_simulate=True,
          host_args=("--binary", "{binary}", "--out", "{qa}/fixture"), platforms=("darwin", "linux"),
          platform_reason=POSIX_STAND_IN_CLIS,
          notes="Host-Python driver: four window processes (prefs_quit_phases.py), each sandboxed (HOME, Blender's "
                "user folders, Angelo's state and connections inside --out) with the stand-in claude CLI; the host "
                "times each quit from the moment the receipt says it was asked for."),
    Suite("test_blender_gpu_startup_fallback.py", GUI,
          "A Vulkan start that died before its first frame is not tried again: OpenGL at the next launch, kept "
          "through preference files read later, Vulkan again when chosen in Preferences, never against "
          "--gpu-backend; a death while start-up scripts run does not count, except a crash on another thread; a crash "
          "marks the record at once; a failed record that cannot be taken is still believed",
          Report("fixture/gpu-startup-fallback.json"), marker="ANGELO_GPU_STARTUP_FALLBACK_OK", timeout=2400,
          host_args=("--binary", "{binary}", "--out", "{qa}/fixture"), platforms=("win32", "linux"),
          platform_reason="Needs a build that can draw with Vulkan and with OpenGL; macOS draws with Metal only.",
          notes="Host-Python driver: twenty-one window processes in one sandboxed profile (gpu_startup_phases.py); four "
                "end themselves during their start and three crash natively (each crash dialog on Windows is closed "
                "as a person closes it, crash_dialog.py). No provider, account or network."),
    Suite("test_blender_start_panel.py", GUI, "Returning user: Angelo's start panel with recent scenes instead of Blender's splash page",
          Report("start-panel.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          notes="Makes the isolated profile a returning one before startup; no network, account or inference."),
    Suite("test_blender_fresh_chat_document.py", GUI, "A fresh chat stays a welcome when a file opens after startup; "
          "a chat with a message still says the document changed", Report("fresh-chat-document.json",
                                                                          require_complete_phase=True),
          default_chat=True, notes="Real default startup and wm.open_mainfile of a saved copy; no provider or account."),
    Suite("test_blender_canvas_states.py", GUI, "Hover, pressed, focus and disabled states on the chat canvas and welcome screen",
          Report("canvas-states.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          notes="Stand-in claude/codex CLIs (fake_provider_cli.py); no browser, account, network or inference.",
          platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS),
    Suite("test_blender_connect_hero.py", GUI, "Before a connection: a waiting field, a showcase over the 3D view, then a focused composer",
          Report("connect-hero.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          notes="Stand-in claude/codex CLIs (fake_provider_cli.py); no browser, account, network or inference.",
          platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS),
    Suite("test_blender_team_chat.py", GUI, "The chat follows the team account: sign-in, access reasons, keys arriving, ready on the team",
          Report("team-chat.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          notes="In-process fake console (fake_team_console.py) and stand-in CLIs; no network, account or inference.",
          platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS),
    Suite("test_blender_team_states.py", GUI,
          "Every team surface tells the states apart: a first launch without a usable key store says nothing about a "
          "team; signed in, expired and removed member each have their own words in the chat, status bar and AI Providers",
          Report("team-states.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          notes="In-process fake console (fake_team_console.py), stand-in key stores and CLIs; no network or inference.",
          platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS),
    Suite("test_blender_crash_handler.py", BACKGROUND, "Native crash handler: seven real crashes in background "
          "children (main and worker threads, a fault inside the handler, held stdout/stderr locks, SIGBUS, a stack "
          "overflow) each leave a readable crash log and end the process within the watchdog bound",
          Report("fixture/crash-handler.json"), marker="ANGELO_CRASH_HANDLER_OK", timeout=900,
          timing_headroom=TimingHeadroom(18.0, 10.14, 10.20, "watchdog_end_s", "s"),
          host_args=("--binary", "{binary}", "--out", "{qa}/fixture"), platforms=("darwin", "linux"),
          platform_reason="POSIX signals: on Windows the crash path is the unhandled-exception filter, and ctypes "
                          "turns an access violation into OSError instead of crashing.",
          notes="Host-Python driver; launches seven --background children, each with its own HOME and temporary "
                "folder. Its crash logs stay outside the suite folder (kept copies are renamed)."),
    Suite("test_blender_update_crash.py", GUI, "Crash dialog, What's New and update notice: states, input, pixels and what is sent",
          Report("update-crash.json", require_complete_phase=True), event_simulate=True, default_chat=True, timeout=720,
          notes="Loopback feed and crash endpoint, throwaway signing key, synthetic crash logs; no network, account or inference."),
    Suite("test_blender_gltf_import_person_gui.py", GUI, "A person's glTF import welds a file with morph targets; a script's keeps the default",
          Report("gltf-import-person.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          timeout=300, notes="Director start; a GLB written in the run's own temporary folder. No network, account or "
                             "inference."),
    Suite("test_blender_denoiser_help_gui.py", GUI, "Cycles' Denoise panels say who OpenImageDenoise is for and why Use GPU is greyed",
          Report("denoiser-help.json", require_complete_phase=True), default_chat=True, timeout=300,
          notes="Director start, then Manual's Render Properties; changes Cycles' compute device in this run's own "
                "preferences only. No network, account or inference."),
    Suite("test_blender_preview_preparing.py", GUI, "Director says Preparing the preview while EEVEE or Cycles prepares, and never over a ready view",
          Report("preview-preparing.json", require_complete_phase=True), default_chat=True, timeout=1200,
          notes="Director start; a new material on the default cube and Material Preview, then 14 s of frames while "
                "background shader work goes on (required on Metal and Vulkan); a new node graph in a view with info text; "
                "then Cycles Rendered until its first result (GPU kernels on a first run, up to 10 min on Metal). "
                "No network, account or inference."),
    Suite("test_blender_firsthour_cases.py", GUI, "Each first-hour case's start fails its checks and its reference fix passes",
          Report("firsthour-cases.json", require_complete_phase=True), timeout=300,
          notes="No model: the eval cases' starting states, checks and reports, from Blender's factory scene."),
    Suite("test_blender_attachment_cases.py", GUI, "Each attachment case's start fails its checks and its reference fix passes",
          Report("attachment-cases.json", require_complete_phase=True), timeout=300,
          notes="No model: the eval cases' files, starting states and checks, from Blender's factory scene."),
    Suite("test_blender_update_addons.py", GUI, "The update card names the add-ons not yet known to work on the new version",
          Report("update-addons.json", require_complete_phase=True), event_simulate=True, default_chat=True, timeout=600,
          notes="Loopback signed feed, throwaway key, three add-ons written into the run's own user folders; no network, "
                "account or inference."),
    Suite("test_blender_ui_kit_gallery.py", GUI, "Every shared UI kit component in every state, English, Arabic and narrow",
          Report("ui-kit-gallery.json", require_complete_phase=True), event_simulate=True,
          notes="A gallery card in the real card_host and synthetic input; no network, account or inference."),
    Suite("test_blender_translation.py", GUI, "Angelo's interface in ja, ar, de and zh-TW on screen, with runtime switching",
          Report("translation.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          options_env=("ANGELO_L10N_LOCALES", "ANGELO_L10N_PSEUDO"),
          notes="Meaningful on build_release_macos.sh (WITH_INTERNATIONAL and the compiled catalogues); on the "
                "development build it records why nothing was translated. ANGELO_L10N_LOCALES picks the languages "
                "(Blender locale ids), ANGELO_L10N_PSEUDO=1 the pseudo-locale.",
          platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS),
    Suite("test_blender_dispatch_fixes.py", GUI, "UI timers, Stop, expiry and recovery",
          Report("dispatch-fixes.json"), event_simulate=True, harness=True),
    Suite("test_blender_edit_context_windows.py", GUI, "Staged Edit-mode kinds keep the stage scene with a second window open",
          Report("edit-context-windows.json")),
    Suite("test_blender_region_visibility_owner.py", GUI, "Visibility RNA preserves inactive screens and the caller context",
          Report("region-visibility-owner.json", require_complete_phase=True), event_simulate=True,
          extra_args=("--debug-memory",)),
    Suite("test_blender_editor_regressions.py", GUI, "Hidden drafts, cached editors and pop-out return",
          Report("editor-regressions.json", require_complete_phase=True), notes=INSTALLED_HOST),
    Suite("test_blender_editor_types.py", GUI, "Editor menu and Python interpreter isolation",
          Report("editor-types.json", require_complete_phase=True), event_simulate=True),
    Suite("test_blender_eval_live_agent_dryrun.py", GUI, "Live-eval driver against a scripted stand-in runtime",
          Report("eval-dryrun.json"), state_in_qa=True, harness=True,
          notes="Runs eval_live_agent_session.py end to end; no provider process, network or account."),
    Suite("test_blender_external_cli.py", GUI, "Real angelo CLI clients against the local read-only listener",
          Report("fixture/external-cli.json"), host_args=("--binary", "{binary}", "--out", "{qa}/fixture"),
          output_root=SHORT_TEMP_ROOT, timeout=420,   # Every platform: a Unix socket, or on Windows the named pipe.
          notes="Host-Python driver; launches one GUI process with --enable-event-simulate itself."),
    Suite("test_blender_external_mcp.py", GUI, "A real MCP launcher process: tools, approvals, Undo steps and the cards",
          Report("fixture/external-mcp.json"), host_args=("--binary", "{binary}", "--out", "{qa}/fixture"),
          options_env=("ANGELO_QA_EXTERNAL_LOOKS",),   # The card's states per language@size (external_mcp_looks).
          # 420 s for the run itself, plus room for six looks (each a GUI process capped at 240 s) when asked.
          output_root=SHORT_TEMP_ROOT, timeout=1800,   # Every platform, as the CLI suite (external_mcp.rst).
          notes="Host-Python driver; launches one GUI process with --enable-event-simulate itself. No provider."),
    Suite("test_blender_autosave_passive_flags.py", BACKGROUND,
          "The build has the MODAL_PASSIVE operator option, every registered Angelo canvas input and passive overlay "
          "carries it and no holding tool does, and auto-save writes <pid>_autosave.blend in the temp folder",
          Report("autosave-passive-flags.json")),
    Suite("test_blender_editing_tool_flags.py", BACKGROUND,
          "The person's operation in progress (input_policy.editing_tools, what agent work and snapshots wait for) "
          "holds for transform, mesh edit, sculpt, paint, gesture and navigation tools read with their real flags "
          "(a sculpt stroke has no Undo flag), and never for Angelo's own operators or an ended render",
          Report("editing-tool-flags.json")),
    Suite("test_blender_script_document_replaced.py", BACKGROUND,
          "An approved script that loads, reverts or reads the startup file (computed names and a raise after it "
          "included) is refused as DOCUMENT_REPLACED and never crashes the background process; controls unchanged",
          Report("script-document-replaced.json"), harness=True),
    Suite("test_blender_script_invalid_mesh.py", BACKGROUND,
          "An approved script that writes a mesh Blender cannot evaluate (a face or an edge naming a missing vertex, "
          "a face past the corner array, with and without a modifier) leaves every mesh valid and never crashes the "
          "background process; valid meshes written the same ways come through untouched",
          Report("script-invalid-mesh.json"), harness=True),
    Suite("test_blender_second_process_file_load.py", BACKGROUND,
          "A second Angelo started in the background on a .blend (this build's binary, as a terminal or an engine's "
          "import starts it) writes no chat of the first: byte-identical with the chat open and with it closed, and "
          "the open chat's next save succeeds; each run records who opened or saved a chat in the second process",
          Report("second-process-file-load.json"),
          notes="Background; starts this binary twice more in the background (a few seconds each); no account."),
    Suite("test_blender_mesh_topology_seal.py", BACKGROUND,
          "A mesh's topology seal (Mesh.topology_seal, Mesh.is_topology_sealed) breaks on every way a script can "
          "write topology: item properties through fresh and kept items, foreach_set, the attribute API, building, "
          "resizing, bmesh and Edit Mode; reading counts, writing positions and evaluating keep it; a new, copied "
          "or loaded mesh is not sealed",
          Report("mesh-topology-seal.json")),
    Suite("test_blender_background_undo_history.py", BACKGROUND, "After the shared headless start-up every background "
          "load starts that file's own Undo history (unmodified, nothing before it, never an earlier file's data); "
          "Global Undo and a bounded step count are forced", Report("background-undo-history.json")),
    Suite("test_blender_fingerprint_packing.py", BACKGROUND, "Exact fingerprint coverage and stale gates",
          Report("results.json")),
    Suite("test_blender_input_capture.py", GUI, "Native Scale/Escape and canvas pointer isolation",
          Report("input-capture.json"), event_simulate=True),
    Suite("test_blender_credential_manager_live.py", LIVE,
          "Real Windows Credential Manager round trips of throwaway test-only items, as an endpoint key is kept",
          Report("fixture/credential-manager-live.json"), window=False, live_env=("ANGELO_QA_LIVE_KEYCHAIN",),
          host_args=("--binary", "{binary}", "--out", "{qa}/fixture"), platforms=("win32",),
          platform_reason="Round trips through Windows Credential Manager; the driver refuses elsewhere.",
          notes="No provider or billing. Host-Python driver; launches one background app process. Needs a signed-in "
                "desktop session. Writes, then deletes, fake-key generic credentials under unique test-only "
                "services; another person's, organization's and profile's slots must read nothing."),
    Suite("test_blender_operator_consumed_input.py", GUI, "Operator.has_answered_input and has_consumed_input on "
          "real modal operators: nothing known before any input; observers and a timer worker answered, never "
          "consumed; RUNNING_MODAL with PASS_THROUGH, a tool's first kept key, a macro's step and a key Scale's "
          "modal key map renames consumed", Report("consumed-input.json"), event_simulate=True),
    Suite("test_blender_keychain_live.py", LIVE, "Real login-Keychain round trips of throwaway test-only items",
          Report("fixture/keychain-live.json"), window=False, live_env=("ANGELO_QA_LIVE_KEYCHAIN",),
          host_args=("--binary", "{binary}", "--out", "{qa}/fixture"), platforms=("darwin",),
          platform_reason="Round trips through the macOS login Keychain; the driver refuses elsewhere.",
          notes="No provider or billing. Host-Python driver; launches one background app process. Writes, "
                "then deletes, fake-key generic passwords under unique test-only services in the caller's "
                "login Keychain, with prompts disallowed."),
    Suite("test_blender_secret_service_live.py", LIVE,
          "Real freedesktop Secret Service round trips (a throwaway GNOME Keyring), as Angelo keeps API keys on Linux",
          Report("fixture/secret-service-live.json"), window=False, live_env=("ANGELO_QA_LIVE_KEYCHAIN",),
          host_args=("--binary", "{binary}", "--out", "{qa}/fixture"), platforms=("linux",),
          platform_reason="Round trips through the Linux Secret Service (libsecret); the driver refuses elsewhere.",
          notes="No provider or billing. Host-Python driver; starts a private D-Bus session with a throwaway GNOME "
                "Keyring (dbus-run-session, gnome-keyring-daemon, gdbus), never the person's keyring, and launches "
                "one background app process."),
    Suite("test_blender_legacy_migration.py", GUI, "Pre-rename preferences, keymaps, .blend data and state",
          Report("fixture/legacy-migration.json"), marker="ANGELO_LEGACY_MIGRATION_OK", timeout=480,
          host_args=("--binary", "{binary}", "--out", "{qa}/fixture"),
          notes="Host-Python driver; launches two window processes (--enable-event-simulate) and one background "
                "process itself, sharing one Blender config folder inside its fixture directory."),
    Suite("test_blender_crash_continue_gui.py", GUI,
          "Continue after Angelo closes: killed (SIGKILL) inside an approved script, relaunched in Director on the "
          "same project, the card's journal counts, the person's Continue, the model reads first, nothing replayed",
          Report("fixture/crash-continue.json"), timeout=600, default_chat=True,
          host_args=("--binary", "{binary}", "--out", "{qa}/fixture"), output_root=SHORT_TEMP_ROOT,
          platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS,
          notes="Host-Python driver; launches two GUI processes itself, kills the first with SIGKILL. The stand-in "
                "claude CLI (fake_provider_cli.py) plays scripted rounds; no account, network or inference."),
    Suite("test_blender_memory_project_resume.py", GUI, "Saved-project brief continuity across launches",
          Report("fixture/memory-project-resume.json"), timeout=420,
          host_args=("--binary", "{binary}", "--out", "{qa}/fixture"), output_root=SHORT_TEMP_ROOT,
          notes="Host-Python driver; launches four GUI processes with --enable-event-simulate itself."),
    Suite("test_blender_native.py", BACKGROUND, "Executor batch, transforms and Python tool path",
          marker="ANGELO_NATIVE_TEST_OK", harness=True),
    Suite("test_blender_native_programs.py", BACKGROUND, "RNA stage isolation, bundles, stale gates, Undo",
          Report("results.json"), gui_superset=True,
          notes="With --gui it runs in a window and adds preview-pixel and preview acceptance checks."),
    Suite("test_blender_context_override_pair.py", BACKGROUND,
          "temp_override never pairs a scene with another scene's view layer: TypeError or the scene's own layer",
          Report("context-override-pair.json"), gui_superset=True,
          notes="With --gui it checks live window restoration after blend_data=None and unavailable screen switches, "
                "plus Edit mode entered with a second window open (the scene dropped mid-operator)."),
    Suite("test_blender_connect_surfaces.py", GUI, "Welcome card, showcase, welcome screen, AI Providers and its form offer "
          "every available subscription alike; Connect Claude from AI Providers",
          Report("connect-surfaces.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS,
          notes="Stand-in claude/codex CLIs (fake_provider_cli.py): ChatGPT signed in, Claude signed out; no browser, "
                "account, network or inference."),
    Suite("test_blender_generation_connect.py", GUI, "No generation account: Media Studio, AI Enhance, flow nodes, Subflow "
          "uses, the Flow sidebar and a run attempt point to AI Providers",
          Report("generation-connect.json", require_complete_phase=True), event_simulate=True,
          notes="One in-memory fixture image key late in the suite; no provider, network or paid request."),
    Suite("test_blender_asset_browser_states.py", GUI, "An Asset Browser's empty and no-results states from its real "
          "counts (RNA), in pixels, in English and German at UI scale 1 and 2; a list with assets draws neither; "
          "Clear search and Generate in Media Studio by real clicks",
          Report("asset-browser-states.json", require_complete_phase=True), event_simulate=True, timeout=420,
          notes="Current File library; one material marked as an asset; no account, provider or network. Needs a "
                "build with SpaceFileBrowser.angelo_listed_count (1.0.5 C++)."),
    Suite("test_blender_file_browser_before_refresh.py", GUI, "A File/Asset Browser not refreshed yet survives what "
          "can reach it in the tick that makes it: a language change, activate_asset_by_id, and a deferred "
          "activation on a just-split browser; each list then reads and the activation lands",
          Report("file-browser-before-refresh.json", require_complete_phase=True), timeout=240,
          notes="Current File asset (one material); no account, provider or network. Each case crashed 1.0.5 and "
                "1.0.6 rehearsal builds with SIGSEGV."),
    Suite("test_blender_file_browser_uninitialized_background.py", BACKGROUND, "An Asset Browser that was never "
          "initialized or refreshed (background mode) survives activate_asset_by_id, its deferred form and "
          "activate_file_by_relative_path, and its Delete poll answers False",
          Report("file-browser-uninitialized-background.json"),
          notes="Background; one Current File material asset; no account, provider or network. Crashed the 1.0.6 "
                "rehearsal build 7ea7499b79b with SIGSEGV."),
    Suite("test_blender_flow_drop_items.py", BACKGROUND, "Images dropped into a Generation Flow become Image steps in "
          "drop order at the drop point, in Media Studio's library; a model is skipped and a non-image reported",
          Report("flow-drop-items.json"), notes="Background; a local library only; no account, provider or network."),
    Suite("test_blender_node_drop_targets.py", GUI, "Real drags from an Asset Browser into a node editor: one or two "
          "images become Image steps of a flow or Image Texture nodes of a material at the drop point, one Undo each; "
          "a 3D model over a flow shows why it can't be dropped (alert pixels, en and de) and adds nothing; Media "
          "Studio's images by library id and its model refused",
          Report("node-drop-targets.json", require_complete_phase=True), event_simulate=True, timeout=540,
          notes="Current File library (three images, one object) and an isolated Media Studio library (two images, "
                "one model; its background writer runs); no account, provider or network. Needs a build with "
                "NODE_OT_angelo_drop_assets (1.0.5 C++)."),
    Suite("test_blender_flow_node_rows.py", BACKGROUND, "Every Generation Flow node's rows and wrapped fields fit in "
          "all 21 languages (Blender's own margins), and a fresh flow draws no alert",
          Report("flow-node-rows.json"), notes="Background; no generation account, provider or network."),
    Suite("test_blender_flow_setup_states.py", GUI, "A Generation Flow is red only where a run failed, in pixels: a "
          "fresh template (en, de, ru), models chosen, new Add-menu nodes, a stopped run; a failed run is red",
          Report("flow-setup-states.json", require_complete_phase=True), timeout=360,
          notes="One in-memory fixture image key; attempts are in-memory library records; no provider, network or "
                "paid request."),
    Suite("test_blender_flow_node_theme.py", GUI,
          "A Generation Flow's node bodies are card_kit's tokens and a shader node in the same session stays stock, in "
          "pixels: PANEL bodies, PANEL_HOVER/CARD buttons, Stop for review on is TEAL_SOFT not blue; en at UI scale 1 "
          "and 2, idle and with a failed step",
          Report("flow-node-theme.json", require_complete_phase=True), timeout=300,
          notes="One in-memory fixture image key; the failed attempt is an in-memory library record; no provider, "
                "network or paid request."),
    Suite("test_blender_removed_id_python_api.py", BACKGROUND,
          "A removed ID given to bpy.data.user_map, file_path_map/foreach, batch_remove, libraries.write, a custom "
          "property, GeometrySet, InlineShaderNodes or a USD hook raises ReferenceError (stock 5.2 crashed); live "
          "IDs still work",
          Report("removed-id-python-api.json"),
          notes="The USD hook case needs a build with USD; without it the report records \"not built\"."),
    Suite("test_blender_temp_data_lifetime.py", BACKGROUND,
          "Temporary BlendData has separate context and target references, survives either Python destruction "
          "order as an invalidated wrapper, and rejects repeated entry or exit",
          Report("temp-data-lifetime.json"),
          notes="Upstream temp_data ownership/lifecycle regressions; no provider, account or network."),
    Suite("test_blender_sub_data_wrappers.py", BACKGROUND,
          "Held RNA and custom-property wrappers survive unrelated edits and reject stale sub-data; "
          "exported numeric arrays keep their original storage until release",
          Report("sub-data-wrappers.json"), timeout=900, notes="One child process per case."),
    Suite("test_blender_sub_data_soak.py", BACKGROUND,
          "Held live and retired sub-data wrappers across CPU renders, a bake, Python drivers and file reload",
          Report("sub-data-soak.json"), timeout=900,
          notes="Completed background jobs only; mid-job load and quit require the separate GUI gate."),
    Suite("test_blender_sub_data_ui_lifetime.py", GUI,
          "Live UI wrappers across maximize/restore and conversion callbacks; file load and quit during CPU renders",
          Report("sub-data-ui-lifetime.json", require_complete_phase=True), timeout=360,
          notes="Isolated factory scene; clean process exit also verifies that quit joined the render worker."),
    Suite("test_blender_instance_alias_wrappers.py", BACKGROUND,
          "Every wrapper and iterator of freed data raises ReferenceError: aliases, views, sub-structs, properties, "
          "arrays and mathutils values, functions, custom properties and UI data, iterators over a freed ID or graph "
          "(view_layer.depsgraph too), a depsgraph step's instance and object, evaluated data freed or replaced, "
          "views across undo (stock 5.2 crashed or read freed memory); live ones still work",
          Report("instance-alias-wrappers.json"), notes="One child process of the binary per case."),
    Suite("test_blender_collection_iter_removal.py", BACKGROUND,
          "A loop that applies or removes the item it was just given goes on, one case per iteration kind: ListBase "
          "(modifiers by operator and remove(), constraints, vertex groups, nodes, markers, IDs, objects behind "
          "links), pointer arrays remove() reallocates (Action F-Curves, groups, slots, group channels, mesh "
          "materials), attributes; ReferenceError, never retired memory, for a gone or ambiguous cursor item, the "
          "owner freed and index-addressed collections (a stated limit)",
          Report("collection-iter-removal.json"), notes="One child process of the binary per case."),
    Suite("test_blender_idprop_assignment_errors.py", BACKGROUND,
          "A failing custom-property assignment raises and keeps the old value: an array item out of range (static "
          "and ordinary), a longer buffer, an unencodable string, a mapping whose len() lies; nothing pending at "
          "the next call (stock 5.2 left SystemError, overflowed the heap or crashed)",
          Report("idprop-assignment-errors.json"), notes="One child process of the binary per case."),
    Suite("test_blender_native_suggestions.py", GUI, "Detected sign-ins suggested, never set up (stand-in status)",
          Report("native-suggestions.json", require_complete_phase=True), event_simulate=True,
          notes="Stand-in native status; never runs the Codex or Claude CLIs or reads a real profile.", harness=True),
    Suite("test_blender_ordered_recovery.py", BACKGROUND, "Ordered scene/file recovery and large export",
          Report("ordered-recovery.json", None, env="ANGELO_ORDERED_RECOVERY_REPORT")),
    Suite("test_blender_metadata_scan.py", BACKGROUND,
          "Descriptor metadata parity, 100k-ID pages, compressed work limits and cancellation",
          Report("metadata-scan.json"), serial=True, timeout=900,
          notes="Creates 100,013 real Blender mesh IDs and streams 2 GiB of zero DATA into gzip; "
                "production-deadline refusals remain failures alongside longer diagnostic receipts."),
    Suite("test_blender_exr_codecs.py", BACKGROUND,
          "Every OpenEXR codec the build writes read by the view reader (own decoder or the child OpenImageIO decoder), "
          "committed fixtures, damaged copies, a path with non-ASCII letters",
          Report("exr-codecs.json"), timeout=600,
          notes="Renders a 37x21 multilayer picture (Cycles on the CPU) and writes 1080p files for the timing receipt."),
    Suite("test_blender_format_restore.py", BACKGROUND,
          "Image-format settings restoration and display copies",
          Report("format-restore.json")),
    Suite("test_blender_read_access.py", BACKGROUND,
          "Const mesh/image reads, unchanged Cycles storage and computed Python getter isolation",
          Report("read-access.json"),
          notes="Requires the full-feature build with real Cycles and the native read helpers; no provider or network.",
          harness=True),
    Suite("test_blender_read_window_lifecycle.py", GUI,
          "Real WM Window removal invalidates native read capsules while the original Window survives",
          Report("read-window-lifecycle.json", require_complete_phase=True), timeout=90,
          notes="Creates and closes only fixture-owned extra windows; drives the native address-read ABI directly."),
    Suite("test_blender_read_tools.py", BACKGROUND,
          "Live data-path reads and .blend file summaries: planted facts, read-only proof, both runtimes",
          Report("read-tools.json"), timeout=420,
          notes="Scripted stand-ins for the Claude and Codex runtimes over the real providers "
                "(read_tools_stand_ins.py); no account or inference."),
    Suite("test_blender_release_features.py", BACKGROUND, "Full-build features: Cycles and OSL, OpenVDB, remesh, Bullet, "
          "Mantaflow smoke and liquid, file I/O round trips, FFmpeg, audio and translations (skipped per feature on the development build)",
          Report("release-features.json"),
          notes="Meaningful on a release build (build_release_macos.sh, build_release_windows.ps1, "
                "build_release_linux.sh); the receipt's full_feature_build says which binary ran. "
                "No GPU kernel compile: the GPU devices are only listed."),
    Suite("test_blender_program_commit_effects.py", GUI, "Staged effects, rollback and real Undo",
          Report("results.json")),
    Suite("test_blender_program_commit_file.py", GUI, "Same feature and Undo matrix through file-backed stages",
          Report("results.json")),
    Suite("test_blender_program_sculpt_undo.py", GUI, "Typed commits preserve artist Sculpt mode and individual Undo steps",
          Report("program-sculpt-undo.json"), harness=True),
    Suite("test_blender_program_names.py", GUI,
          "Object names in program order, joins and conversions, by QA commit and the production Undo bridge",
          Report("program-names.json"), harness=True),
    Suite("test_blender_stage_id_names.py", GUI,
          "Staged ID copies keep their live names (materials, groups, Worlds, Actions); refusals stay correctable",
          Report("stage-id-names.json"), harness=True),
    Suite("test_blender_sculpt_checkpoint_bundle.py", GUI,
          "Complete shared-mesh Sculpt capture, safety, Restore and continued editing",
          Report("sculpt-checkpoint-bundle.json"), serial=True, state_in_qa=True,
          options_env=("ANGELO_SCULPT_CHECKPOINT_VARIANT",),
          notes="Fresh factory process for each shared (default), dyntopo, corrupt and post-failure variant; no provider."),
    Suite("test_blender_sculpt_checkpoint_external.py", GUI,
          "Normal artist Save and self-contained Sculpt checkpoint recovery with external multires data",
          Report("sculpt-checkpoint-external.json", require_complete_phase=True),
          serial=True, state_in_qa=True,
          notes="Fresh factory process; relocates only owned QA external data and restores it in finally; no provider."),
    Suite("test_blender_checkpoint_preview_jobs.py", GUI,
          "Ten Sculpt and ten Object Mode Restores, each with icon and material preview jobs started in the same tick",
          Report("checkpoint-preview-jobs.json", require_complete_phase=True), serial=True, state_in_qa=True,
          notes="The runner's timeout is the hang watchdog for a read joining a preview job under the GIL."),
    Suite("test_blender_work_guard_jobs.py", BACKGROUND,
          "Restart to Update's work guard, the live view and bindings see a real Ocean bake and an Alembic import "
          "job, which no closed list names; the asset catalog checks read and put back their setting",
          Report("work-guard-jobs.json"),
          notes="Needs Alembic (every release build has it); the jobs end when the process quits."),
    Suite("test_blender_checkpoint_preview_jobs_background.py", BACKGROUND,
          "Ten Restores and ten Python-started open_mainfile calls, each with preview jobs started first",
          Report("checkpoint-preview-jobs-background.json"), serial=True, needs_opengl=True,
          notes="The runner's timeout is the hang watchdog for a read joining a preview job under the GIL."),
    Suite("test_blender_sculpt_checkpoint_review.py", GUI,
          "Same Multires object in two graphs: exact Restore/Undo restore, late-failure reload, one commit step, sealed pair",
          Report("sculpt-checkpoint-review.json", require_complete_phase=True), serial=True, state_in_qa=True,
          notes="Needs a WITH_GTESTS build (native fixture seams); fresh factory process; no provider.", harness=True),
    Suite("test_blender_native_checkpoint_cold_recovery.py", GUI,
          "Native checkpoint capsule, cold reader, safety and load-handler conflicts",
          Report("native-checkpoint-cold-recovery.json"), serial=True),
    Suite("test_blender_harness_confined.py", BACKGROUND,
          "The test harness's grant scope, which exists with --enable-event-simulate, is never an agent script's: "
          "every way a confined script could reach it is refused and nothing is granted",
          Report("harness-confined.json"), timeout=180, harness=True,
          notes="The coordinator's 2.0.0 condition for suites that stand in for the person: the harness is inert in a "
                "shipped app (test_blender_guard_authority) and refused to agent code where it exists (this suite)."),
    Suite("test_blender_guard_authority.py", BACKGROUND,
          "Grant authority in C: the module holds no settable state, the ledger widens only in a grant scope, no "
          "ticket without a window, and a confined script is admitted only for its exact text and refused every grant",
          Report("guard-authority.json"), harness=False),   # Proves the harness refused without the flag.
    Suite("test_blender_checkpoint_content_binding.py", BACKGROUND,
          "Content binding: a same-size rewrite keeping the stamp refuses safety, pair and Restore; POST and hasher "
          "admission; no API returns the binding",
          Report("checkpoint-content-binding.json"), serial=True, platforms=("darwin", "win32"),
          platform_reason="Linux coarse kernel mtimes: checkpoint_seal.coarse_timestamps predicts an ext4 volume "
                          "coarse there. Linux support comes in 2.1.0.",
          notes="Restores the factory scene per case; the Sculpt-gate case runs only in a WITH_GTESTS build."),
    Suite("test_blender_snapshot_segmentation.py", BACKGROUND,
          "Native snapshot segmentation: a closed descriptor refused, cancelled() asked every 64 MiB (stops, never asked "
          "again, errors raised), the caller's descriptor kept, a cancelled ingest stays a full copy",
          Report("snapshot-segmentation.json")),
    Suite("test_blender_program_preview.py", GUI, "Preview pixels and artist-state restoration",
          Report("results.json")),
    Suite("test_blender_mirror_object.py", GUI, "Mirror origin identity, staged geometry, stale bindings, Undo and partial checks",
          Report("mirror-object.json", require_complete_phase=True), timeout=600,
          notes="Finite native stage/commit/Stop cases; no provider, runtime, account or network.", harness=True),
    Suite("test_blender_program_stress.py", GUI, "Recorded Claude plans replayed through the live-eval driver under timing stress",
          Report("program-stress.json"), event_simulate=True, state_in_qa=True, timeout=2400, harness=True,
          notes="No provider process, network or account; ANGELO_STRESS_CYCLES (default 100) x 6 tasks."),
    Suite("test_blender_provider_pool.py", GUI, "Preferences and model pool with fixture catalogs",
          Report("provider-pool.json", require_complete_phase=True),
          variants=WORKER_CHAT_HOST, harness=True),
    Suite("test_blender_runtime_recovery.py", BACKGROUND, "Exact-binary runtime recovery regressions",
          Report("runtime-recovery.json", None), harness=True,
          timing_headroom=TimingHeadroom(1.5, 0.0005, 0.001, "guard_stop_s", "s")),
    Suite("test_blender_saved_keys.py", BACKGROUND, "Saved API keys through real operators with a fake Keychain",
          Report("saved-keys.json"), harness=True,
          timing_headroom=TimingHeadroom(0.25, 0.00174, 0.00264, "longest_restart_pump_s", "s")),
    Suite("test_blender_shared_keys.py", BACKGROUND, "One Google key for Gemini Images and coding, real operators",
          Report("shared-keys.json"), harness=True),
    Suite("test_blender_scene_catalog_graphs.py", BACKGROUND, "Catalog geometry-node composability",
          Report("results.json", "completed")),
    Suite("test_blender_scene_delta_producers.py", BACKGROUND,
          "Scene delta across the native and Python field-digest producers; link-cap overflow",
          Report("results.json", "completed")),
    Suite("test_blender_scene_queries.py", BACKGROUND, "Scene intelligence queries",
          Report("results.json", "completed")),
    Suite("test_blender_scene_query_freshness.py", BACKGROUND, "Query freshness and two-turn Noise edit",
          Report("results.json", "completed")),
    Suite("test_blender_scene_validation.py", BACKGROUND, "Deterministic verification on staged copies",
          Report("scene-validation.json")),
    Suite("test_blender_script_rollback.py", BACKGROUND,
          "A script that raised: rolled back only when the scene is as it was; Undo steps of scripts counted",
          Report("script-rollback.json"), harness=True),
    Suite("test_blender_renamed_api_errors.py", BACKGROUND,
          "Errors for names Blender 4.x/5.x renamed or removed name the 5.2 replacement; same exception, no alias; "
          "unlisted names keep stock's text",
          Report("renamed-api-errors.json")),
    Suite("test_blender_sculpt.py", GUI, "Sculpt engine, Undo, offscreen pixels and snapshots",
          Report("sculpt-qa.json"), harness=True),
    Suite("test_blender_sculpt_engine_fixes.py", GUI, "Stroke originals, mixed Undo, tilt and input",
          Report("sculpt-engine-fixes.json")),
    Suite("test_blender_sculpt_handles.py", GUI, "Sculpt tools by scene handle on every path (binding and edit) "
          "and refusals before an edit that say nothing ran", Report("results.json"), timeout=300),
    Suite("test_blender_sculpt_regressions.py", GUI, "Five sculpt audit reproductions",
          Report("sculpt-regressions.json"), harness=True),
    Suite("test_blender_sculpt_safety_fixes.py", GUI, "Sculpt budget and view safety",
          Report("results.json", "completed")),
    Suite("test_blender_sculpt_undo_accounting.py", GUI, "Encoded-byte Undo accounting and pruning",
          Report("sculpt-undo-accounting.json"),
          extra_args=("--log", "undo,undo.sculpt", "--log-level", "debug")),
    Suite("test_blender_sculpt_workflow.py", GUI, "Sculpt programs, regions and working levels",
          Report("sculpt-workflow.json"), harness=True),
    Suite("test_blender_sculpt_workflow_fixes.py", GUI, "Landmarks, silhouettes and reference progress",
          Report("sculpt-workflow-fixes.json"), harness=True),
    Suite("test_blender_perf_ratchet.py", BACKGROUND, "Instruction-count ratchet: every benchmark operation within perf_ceilings.json",
          Report("fixture/perf-ratchet.json"), marker="ANGELO_PERF_RATCHET_OK", serial=True, timeout=2700,
          host_args=("--binary", "{binary}", "--out", "{qa}/fixture"), platforms=("darwin",),
          platform_reason="Instruction counters (proc_pid_rusage) exist only on macOS; the driver fails closed elsewhere.",
          notes="Host-Python driver; runs the execution, snapshot, stage-compression, view-check, long-session, "
                "session-journal and native-read benchmarks one after another in background app processes. macOS only (instruction counters); fails closed elsewhere. "
                "After a pass, perf_ratchet.py <receipt> --stamp records the measurement."),
    Suite("test_blender_shared_sessions.py", LIVE, "Real Codex resume with a fixture Claude lead",
          Report("shared-sessions.json"), window=False, live_env=("ANGELO_QA_LIVE_CODEX", REAL_PROVIDERS),
          notes="Sends ordinary-tier requests on the account-2 ChatGPT profile (ANGELO_TEST_REAL_PROVIDERS)."),
    Suite("test_blender_snapshot_dedup.py", BACKGROUND, "Deduplicated snapshots: real captures, ingestion, exact restores",
          Report("snapshot-dedup.json")),
    Suite("test_blender_bake_maps_agent_start.py", GUI,
          "The agent's own BAKE_MAPS start through angelo_job_start (precondition, then execute): the executor's and "
          "the job host's validations take the canonical request, the job ends done with the ORM files and a baked "
          "material, the person's materials unchanged, no stall. The real Controller also approves a queued node "
          "map with a linked namesake, then checks callback failures, atlas zero-fill and stale starts",
          Report("bake-maps-agent-start.json"), timeout=480, harness=True,
          extra_args=("--log", "angelo.bake.guard", "--log-level", "info"),
          notes="Real Cycles CPU bakes at 64 and 128 px; no provider or account."),
    Suite("test_blender_bake_delta_job.py", GUI,
          "The 2.1.0 bake additions end to end: a high-to-low BAKE_MAPS job for Unreal through angelo_job_start from "
          "Blender's default bake distances; Unreal's packing, the measured distances used, the bake check's facts and "
          "the baked material in the receipt; the person's settings, materials and Render Result unchanged; no stall",
          Report("bake-delta-job.json"), timeout=600,
          notes="A real Cycles CPU bake at 256 px; stand-in conversation, no provider or account."),
    Suite("test_blender_bake_sets_job.py", GUI,
          "Two name-paired high-to-low pieces into one texture set with every mesh map in ONE BAKE_MAPS job through "
          "angelo_job_start: one set of files, each pair's own measured distances, no overlap, one baked material, "
          "a bake check per piece, the material IDs and curvature read back; the person's data unchanged; no stall",
          Report("bake-sets-job.json"), timeout=900,
          extra_args=("--log", "angelo.bake.guard", "--log-level", "info"),
          notes="Real Cycles CPU bakes at 256 px; stand-in conversation, no provider or account. Logs the guarded "
                "bakes' main-thread lock hold times (angelo.bake.guard)."),
    Suite("test_blender_bake_light_atlas_job.py", GUI,
          "Lighting maps of two high-to-low pairs into one shared set through angelo_job_start: the later pair's hits "
          "win and its misses, the margin-padded ones included, keep the earlier pair's light in the published file",
          Report("bake-light-atlas-job.json", require_complete_phase=True), timeout=600,
          notes="Real Cycles CPU bakes at 64 px; stand-in conversation, no provider or account."),
    Suite("test_blender_bake_sets_card.py", GUI,
          "The Bake Maps card on several low and high pieces by real clicks: pairs read from the names, High to low, "
          "One Texture Set for All and a mesh map clicked, one job with one set and one baked material, Use assigns "
          "it to both low pieces only",
          Report("bake-sets-card.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          timeout=720, notes="Real Cycles bakes at 1K on this machine's device; no provider or account."),
    Suite("test_blender_card_launch_targets_gui.py", GUI,
          "Scatter's and Pixel Art's direct runs act on their launch's targets (W-20 r4): Scatter from the selection "
          "under a scene override with the window's scene camera active makes its system in the override's scene on "
          "its active mesh and instances its linked asset, never the window scene's mesh of that name; a script's "
          "explicit active and selected objects are kept, a foreign one refused; Pixel Art sets up the override's "
          "mesh while the window's mesh stays in Edit Mode",
          Report("card-launch-targets.json"), timeout=300,
          notes="No account, network or GPU: Angelo enabled in a factory-startup window; a library file written to "
                "the QA folder."),
    Suite("test_blender_card_scope_gui.py", GUI,
          "A card's UV Layout run keeps its launch view layer (W-20 r1 MUSTs 1-2): Bake Maps' Unwrap for a mesh in "
          "view layer LA while the window shows LB with another mesh active (in Object Mode, then in Edit Mode) lays "
          "out only that mesh and leaves the other untouched; removing LA mid-pack stops the run and puts the UVs back; "
          "in a split view a mesh without UVs gets a real map whichever pane shows it; a pack Blender cancels (a "
          "Local View hides the mesh) is refused and rolled back by both drivers",
          Report("card-scope-gui.json"), timeout=1110,   # The suite's BUDGET (test_blender_card_scope_gui.py).
          notes="No account, network or GPU: Pack Islands' own jobs in a factory-startup window."),
    Suite("test_blender_bake_card_states.py", GUI,
          "Every state of the Bake Maps card: nothing selected, two pieces at 1x and 2x scale (it fits), Arabic, "
          "Tab and Space to One Texture Set for All, a piece without UVs named with its fix and unwrapped, the "
          "custom packed map, the tallest state's options scrolled top to end with Bake in view (and in Arabic)",
          Report("bake-card-states.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          timeout=420, notes="No bake runs (only UV Layout's unwrap of one piece); no provider or account.",
          variants=(Variant("en", (), "English"),
                    Variant("de", (("ANGELO_BAKE_CARD_QA_LANGUAGE", "de_DE"),), "German: the longest labels"),
                    Variant("narrow", (), "A narrow 1024 x 700 window", (1024, 700)),
                    Variant("tool_header", (("ANGELO_BAKE_CARD_QA_TOOL_HEADER", "1"),),
                            "A 1024 x 700 window with the 3D view's tool header shown", (1024, 700)))),
    Suite("test_blender_bake_auto_cage.py", BACKGROUND,
          "The automatic cage: where one measured extrusion leaves a tall part out, the per-vertex cage bakes its "
          "colour over its vertex; a held-out spike on a sphere; nothing of the cage left behind; mirrored sources (an "
          "open sheet wound either way, a closed slab), a uniformly scaled mirrored plane and a held-out mirrored plane "
          "are measured and baked; a non-uniform scale (a parent's, negative, a parent chain's shear) is refused with "
          "the reason, on the card too, and a 1e-6 near-uniform scale is measured",
          Report("bake-auto-cage.json"), timeout=600,
          notes="Real Cycles CPU bakes at 128 px; development and held-out shapes reported apart."),
    Suite("test_blender_bake_mesh_maps.py", BACKGROUND,
          "Mesh maps against closed forms: curvature's sign on convex and concave edges and flat faces at any "
          "density and scale, thickness of thin and thick parts, object-space normals, exact material ID colours",
          Report("bake-mesh-maps.json"), timeout=600,
          notes="Real Cycles CPU bakes at 128 px; development and held-out shapes reported apart."),
    Suite("test_blender_long_jobs.py", GUI, "Background jobs on Blender's own jobs: renders, bakes and exports with "
          "progress, cancel, restore, queue, time budget, file load and crash recovery",
          Report("long-jobs.json", require_complete_phase=True), timeout=600,
          notes="Real Cycles CPU renders and bakes on tiny scenes; stand-in conversation, no provider or account."),
    Suite("test_blender_render_deadline.py", GUI, "A job's time budget is enforced by its own break check: a GPU still "
          "stopped while the main thread is held up, a texture bake, and neither the person's later render nor "
          "another scene's render ever stopped by it",
          Report("render-deadline.json", require_complete_phase=True), timeout=600,
          notes="Real Cycles GPU renders and a bake on small scenes (fails when no GPU is listed); stand-in "
                "conversation, no provider or account."),
    Suite("test_blender_render_child.py", GUI, "Heavy Cycles render jobs run in a child Angelo on a copy of the scene: "
          "the person's settings back and edits never reaching the picture, Cancel and the time budget ending the "
          "process from the watchdog, the person's F12 untouched, a stopped animation's frames kept",
          Report("render-child.json", require_complete_phase=True), timeout=900,
          notes="Real Cycles renders (the GPU when one is listed) on small scenes; stand-in conversation, no "
                "provider or account."),
    Suite("test_blender_render_kernels.py", GUI, "A first Cycles render that compiles its kernels: a short budget is "
          "not spent on the compile, the card says so, the next estimate leaves it out, a later child render compiles "
          "and archives nothing again (every backend)",
          Report("render-kernels.json", require_complete_phase=True), timeout=900,
          options_env=("ANGELO_RENDER_KERNELS_FORCE_RECOMPILE",),   # Its reuse check's fail-first proof.
          notes="Real Cycles renders (the GPU when one is listed). Proves the compile path only when run cold: an app "
                "copy with its own bundle id and a fresh HOME."),
    Suite("test_blender_job_restore.py", BACKGROUND, "What a job changes for itself is put back exactly: constrained "
          "settings, settings found by name, a bake's material node and new image, also from a file saved meanwhile",
          Report("job-restore.json")),
    Suite("test_blender_production_bakes.py", GUI, "High-to-low and cage texture bakes as jobs: the planted detail in the "
          "baked pixels, the approval, Cancel, a failure, and the selection, mode and material left exactly as they were",
          Report("production-bakes.json", require_complete_phase=True), timeout=600,
          extra_args=("--log", "angelo.bake.guard", "--log-level", "info"),
          notes="Real Cycles CPU bakes on a 64-pixel image; stand-in conversation, no provider or account. Logs the "
                "guarded bakes' main-thread lock hold times (angelo.bake.guard)."),
    Suite("test_blender_bake_maps_correctness.py", BACKGROUND, "Bake every map at once: each channel's numbers "
          "against native bakes, a reference render and closed forms, on development and held-out materials (mixes, "
          "groups, procedurals, HDR emission, cutouts, two materials, UDIM tiles, displacement, high to low), the "
          "files read back per packing preset, and the person's materials untouched",
          Report("bake-maps-correctness.json"), timeout=600,
          notes="Real Cycles CPU bakes at 64 pixels; no job, window, provider or account."),
    Suite("test_blender_bake_maps_headless.py", BACKGROUND, "Scriptable headless bpy.ops.angelo.bake_maps: auto-"
          "registration in --background, explicit CANCELLED on empty selection, zero-arg packed internal images, "
          "folder output + assign_material -> GLB export pipeline, high-to-low selected-to-active, EXR/atlas, and "
          "GUI card default preservation",
          Report("bake-maps-headless.json"), timeout=300,
          notes="Real Cycles CPU headless bakes at 64 pixels; isolated factory-startup background instance."),
    Suite("test_blender_bake_light_node_maps.py", BACKGROUND, "Lighting and node maps: each Cycles lighting map "
          "against closed forms (a BSDF's colour pass, an emitter through Combined, a sun's shadow behind a known "
          "occluder, a pass with colour as the pass times the colour, Blender's own Combined bake) with the bake "
          "panel's passes set otherwise; node maps against the node output's closed form (a value on its own "
          "material only, a vector below zero, held out a colour ramp read high to low); UDIM tiles, files read back "
          "with their native channel counts, sample types and stored ranges, refusals, the person's materials untouched",
          Report("bake-light-node-maps.json"), timeout=600,
          notes="Real Cycles CPU bakes at 64 pixels; no job, window, provider or account."),
    Suite("test_blender_bake_modifier_materials.py", BACKGROUND, "Node maps on a source whose Geometry Nodes "
          "Set Material gives a face an emissive material no slot holds: 0 there with the modifier on everywhere, on "
          "for render only and switched by Is Viewport, and the node's value where only the viewport shows it",
          Report("bake-modifier-materials.json"), timeout=600, autoexec_preference=True,
          notes="Real Cycles CPU bakes at 64 pixels; no job, window, provider or account. Auto-run on: a scripted "
                "driver's Python must be what a render would run, to prove admission never runs it unapproved."),
    Suite("test_blender_bake_writers.py", BACKGROUND, "Texture-set recovery and admission without a worker: Undo "
          "into two scenes carrying one scratch record (the original in one, a copy under its name in the other) "
          "through the add-on's own Undo hook, either scene first; idle, no document-depsgraph preview and no refusal",
          Report("bake-writers.json"), timeout=300,
          notes="Enables the add-on for its Undo hook; keeps the background document's Undo history. No bake, "
                "worker, window, provider or account."),
    Suite("test_blender_scene_preview_eval.py", BACKGROUND, "A scene's asset preview when nothing evaluated the "
          "scene: one made in the file and, held out, one appended from another file, each never shown, get a preview "
          "and an evaluated graph with their camera instead of a crash; a graph evaluated before is left as it is",
          Report("scene-preview-eval.json"), timeout=300, needs_opengl=True,
          notes="Synchronous Workbench preview renders (OpenGL) in background Blender; no add-on, job, window, "
                "provider or account."),
    Suite("test_blender_bake_light_sessions.py", BACKGROUND, "One multi-pass bake against one bake each: every "
          "texel of every lighting map the same on a target, with denoising on, with adjacent-face margins around "
          "islands and, held out, from two sources (the bake target switching inside the session)",
          Report("bake-light-sessions.json"), timeout=600,
          notes="Real Cycles CPU bakes at 64 pixels; no job, window, provider or account."),
    Suite("test_blender_bake_writers_gui.py", GUI, "Texture-set admission against real jobs in the running app: "
          "another scene's thumbnail (it draws the scene's cube) refuses the admission and a runner's start "
          "WRITER_BUSY by name before anything is evaluated, a material preview never does, a scene nothing evaluated "
          "waits unevaluated while that thumbnail, or a point-cache bake, runs and is drawn by itself once it ends; "
          "the Bake Maps card's job, queued, dequeued by the manager's poll while a thumbnail runs, fails busy and "
          "draws the sentence in the interface language with Try Again, which sends the same request and bakes it "
          "once the thumbnail ends, each bake invoked with its scratch images held by the runner's own reference, "
          "none left after",
          Report("bake-writers-gui.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          timeout=900,
          notes="Real preview, cloth point-cache and Cycles CPU bake jobs at 512 px; no provider or account."),
    Suite("test_blender_preview_requests_gui.py", GUI, "Icon preview requests that code they run frees or restarts: "
          "a driver refreshing its own scene's thumbnail from inside the job's init gets it drawn (the run asked for "
          "after the kill starts), a driver closing the job's window from its init, the job started at once or by "
          "its own timer behind a point-cache bake, leaves the app running and no job gating a later thumbnail, and "
          "Generate Preview from Object draws the active object into another asset's preview and keeps it while the "
          "window draws its icon",
          Report("preview-requests-gui.json", require_complete_phase=True), default_chat=True,
          extra_args=("--threads", "1"), autoexec_preference=True, timeout=600,
          notes="Real Workbench preview jobs; --threads 1 so Python drivers run inside a job's init on the main "
                "thread; no provider or account."),
    Suite("test_blender_bake_light_node_job.py", GUI,
          "Lighting and node maps in the running app: the agent's BAKE_MAPS start with Combined, Shadow and Diffuse "
          "Color maps and a node map through angelo_job_start, done with every file and the samples in its facts; "
          "the Bake Maps card's Lighting and Node Maps section chosen with clicks (the node's second output from its "
          "list, drawn in German), its request and its job to done, and a German custom-packed filename refusal; "
          "Stop inside the first pass, inside the third and while writing (the batch's progress slots), then a plain "
          "bake, a render and a refused invoked multi-pass bake that keeps its images; the person's material "
          "unchanged, no stall",
          Report("bake-light-node-job.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          timeout=1200,
          notes="Real Cycles CPU bakes at 128 px, 1K and 2K; stand-in conversation, no provider or account."),
    Suite("test_blender_bake_maps_shading.py", BACKGROUND, "Bake every map at once on shapes a review found: film "
          "exposure and clamping, shaders passed into nested groups, a colour on the Surface socket, Principled alpha "
          "on emission, a colour in a float input, OpenEXR read back by Angelo, a bake that wrote nothing",
          Report("bake-maps-shading.json"), timeout=600,
          notes="Real Cycles CPU bakes at 64 pixels; no job, window, provider or account."),
    Suite("test_blender_bake_targets.py", BACKGROUND, "Which Cycles bakes bake and which fail: Selected to Active "
          "from every source type (sources without texels skipped), objects Cycles does not render fail with the "
          "reason, a bake after a Persistent Data render with Cryptomatte and AOV equals a plain bake, two images",
          Report("bake-targets.json"), timeout=600,
          notes="Real Cycles CPU bakes at 32 pixels; no job, window, provider or account."),
    Suite("test_blender_baked_export.py", BACKGROUND, "Baked materials at export: the web export, the engine link's "
          "live export and its background write-back write each bound target with its baked set (one ORM image for "
          "occlusion and metallic-roughness), a twin sharing the mesh keeps its own, a mesh, UV or material edit is "
          "stale, the option off, an assigned baked material, each packing preset, and the person's slots "
          "untouched, on development and held-out targets",
          Report("baked-export.json"), timeout=600,
          notes="Real Cycles CPU bakes at 64 pixels and one background Angelo for the write-back; no window, "
                "provider or account."),
    Suite("test_blender_baked_export_shading.py", BACKGROUND,
          "Every value that computes a shader's output makes a baked material stale, display-only edits don't: "
          "each shader node type's writable properties, inner structs and socket values one at a time, ramp "
          "stops, curve points, a group's inner value, script text and file, the active output",
          Report("results.json"), notes="No provider, account or network."),
    Suite("test_blender_baked_export_stale.py", BACKGROUND, "When a baked material goes stale: every edit that changes "
          "what a bake reads (geometry, UVs, face material assignments, shading, node values, slots, painted image "
          "pixels, modifier settings, geometry within AO reach, a placement a node reads, high-to-low sources and "
          "cage) makes the binding stale, and selection, renaming and moves out of reach don't, on development and "
          "held-out scenes",
          Report("baked-export-stale.json"), timeout=600,
          notes="Digests without bakes, plus one real Cycles CPU high-to-low bake at 64 pixels; no window, provider "
                "or account. Scene files after the receipt run the same battery on them (held out)."),
    Suite("test_blender_baked_export_hidden.py", BACKGROUND, "Baked materials and the viewport: hiding with the eye or "
          "disabling in viewports (an instancer, a collection instance, a modified neighbour, a high-to-low source) "
          "leaves a binding current, an edit to what a hidden object shows makes it stale, render visibility and "
          "Show Instancer for renders count, and unsaved paint on every UDIM tile makes it stale (the native "
          "reader, _bpy._angelo_digest)",
          Report("baked-export-hidden.json"), timeout=600,
          notes="Digests without bakes, four 4K UDIM tiles; no window, provider or account. Needs the built app's "
                "native reader."),
    Suite("test_blender_baked_export_buffers.py", BACKGROUND, "A baked material is current exactly when a bake now "
          "reads the pixels its bake read: an image Cycles copies from memory (packed after its file was saved "
          "over, a UDIM image with a generated tile, unsaved edits) and plain files, packed and generated images "
          "across a Reload and a save and reopen, with real bakes (the native reader, _bpy._angelo_digest.pixels)",
          Report("baked-export-buffers.json"), timeout=600,
          notes="Real Cycles CPU emission bakes at 8 pixels; no window, provider or account. Needs the built app's "
                "native reader."),
    Suite("test_blender_saved_file.py", BACKGROUND, "A save's save_post handlers name the file it wrote as the save "
          "identified it (os.stat's values), and a file put at the path after the rename is never "
          "taken for the save", Report("saved-file.json"),
          notes="Small .blend saves in a temporary folder; no window, provider or account. Needs the built app's "
                "_bpy._angelo_saved."),
    Suite("test_blender_image_read_files.py", BACKGROUND, "The file Blender reads for an image's frame, tile or "
          "view: frame file names and frame numbers equal Blender's own, a sequence frame's or a view's file saved "
          "again makes a baked material stale (another frame's doesn't), and the open file lists a tile set "
          "without tile 1001 as present",
          Report("image-read-files.json"), notes="Digests without bakes, 8-pixel PNGs; no window, provider or "
                                                 "account."),
    Suite("test_blender_bake_maps_job.py", GUI, "The Bake Maps card and its job: the + menu row, the card on the "
          "selection, the job's progress in the corner, the Unreal preset's files, the baked material and Use, a "
          "stopped bake that leaves nothing behind, the main thread's longest gap and the GPU; the card clear of the "
          "crate composing and in the corner, at the default size and in a 1024 x 700 window",
          Report("bake-maps-job.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          timeout=600,
          notes="Real Cycles bakes at 2K and 4K on this machine's device; no provider or account.",
          variants=(Variant("default", (), "The default window"),
                    Variant("narrow", (), "A narrow 1024 x 700 window", (1024, 700)))),
    Suite("test_blender_bake_output_safety.py", BACKGROUND, "Mixed bake recovery over native image buffers and "
          "individual compositor output suffix admission",
          Report("bake-output-safety.json"), notes="Tiny native images and compositor nodes; no render or bake job."),
    Suite("test_blender_production_renders.py", GUI, "Stereo, multi-view and File Output renders as jobs: exactly the "
          "approved files with Blender's own pixels per view and item, whole frames on cancel, paths restored",
          Report("production-renders.json", require_complete_phase=True), timeout=720,
          notes="Real Cycles CPU renders at 64 pixels; stand-in conversation, no provider or account."),
    Suite("test_blender_render_deliverables.py", GUI, "Render deliverables as jobs (VFX audit A2): the scene's own "
          "format (multilayer OpenEXR with passes, TIFF), shot names and frame step, refusals, settings untouched",
          Report("render-deliverables.json", require_complete_phase=True), timeout=600,
          notes="Real Cycles CPU renders at 48 pixels, one sample; stand-in conversation, no provider or account."),
    Suite("test_blender_shot_video.py", GUI, "Video from the scene: a format MP4 animation publishes its frames and a "
          "complete H.264 MP4; a shot from the camera renders EEVEE first/last frames and a Workbench MP4 move",
          Report("shot-video.json", require_complete_phase=True), timeout=600,
          notes="Needs a build with FFmpeg (release config). Real renders at 97x54 to 854x480; stand-in conversation."),
    Suite("test_blender_bake_maps_udim_start.py", GUI,
          "A texture set of an object whose UDIM tiles start past 1001 (1002 and 1003) through angelo_job_start: done, "
          "a Base Color file per tile and none for 1001, each its tile's colour (its scratch images failed in the "
          "running app before 2.2.0)",
          Report("bake-maps-udim-start.json", require_complete_phase=True), timeout=500,
          notes="Real Cycles CPU bakes at 64 px; stand-in conversation, no provider or account."),
    Suite("test_blender_udim_bakes.py", GUI, "UDIM texture bakes as jobs: only the tiles the faces lie in change, every "
          "tile published with its number, a cancel reloads the saved tiles, the person's tile files never written",
          Report("udim-bakes.json", require_complete_phase=True), timeout=600,
          notes="Real Cycles CPU bakes on 32- and 256-pixel tiles; stand-in conversation, no provider or account."),
    Suite("test_blender_disk_simulation.py", GUI, "Simulation bakes cached on disk as jobs: a file per frame inside the "
          "job's output, read by a path from the .blend after reopening and moving the project, restored on cancel",
          Report("disk-simulation.json", require_complete_phase=True), timeout=720,
          notes="Real geometry-nodes bakes on a tiny simulation; stand-in conversation, no provider or account."),
    Suite("test_blender_mantaflow.py", GUI, "Mantaflow smoke baked as Blender's own job in a saved project: the main "
          "thread keeps serving timers, a data file per frame, frames read back, the smoke in the viewport, Pause Bake",
          Report("mantaflow.json", require_complete_phase=True), timeout=720,
          notes="Real Mantaflow CPU bakes at 32 and 64 voxels; no Angelo job tool, provider or account. Skips on a "
                "build without Mantaflow."),
    Suite("test_blender_fluid_jobs.py", GUI, "Mantaflow bakes as jobs: refusals, a file per frame published and read by "
          "a path from the .blend, a cancel through the job's stop with the domain state and an earlier cache put "
          "back exactly, a file saved mid-bake, the disk guard",
          Report("fluid-jobs.json", require_complete_phase=True), timeout=900,
          notes="Real Mantaflow CPU bakes at 24 voxels; stand-in conversation, no provider or account. Skips on a "
                "build without Mantaflow or the fluid job."),
    Suite("test_blender_fluid_varied.py", GUI, "Held-out Mantaflow bakes as jobs: fire with noise at frames 3-12 in a "
          "non-uniformly scaled domain, a 15 cm Modular smoke-and-fire domain with non-ASCII names, a Replay liquid "
          "with mesh, speed vectors and spray; Blender's own grid, every cache published and played",
          Report("fluid-varied.json", require_complete_phase=True), timeout=1200,
          notes="Real Mantaflow CPU bakes at 32-44 voxels; stand-in conversation, no provider or account. Skips on "
                "a build without Mantaflow or the fluid job."),
    Suite("test_blender_job_desktop.py", GUI, "A real job holds the system awake while it runs (read back from the "
          "OS), releases it when none is left, honours the preference, and its long end reaches the desktop calls",
          Report("job-desktop.json", require_complete_phase=True), options_env=("ANGELO_WINDOWS_JOB_DESKTOP",),
          notes="Real Cycles CPU renders at 64 pixels; stand-in conversation, no provider or account. The system's "
                "permission question is never shown in an automation run."),
    Suite("test_blender_job_card.py", GUI, "Background-job approval, chat card states (hover, pressed, focus, "
          "disabled), Cancel and Open clicks, notices and the status-bar item",
          Report("job-card.json", require_complete_phase=True), event_simulate=True,
          notes="Stand-in job runners in the real manager; screenshots of every card state."),
    Suite("test_blender_flows.py", GUI, "Generation Flows: node tree, captures, runs, reuse, approval and run cards with fixture providers",
          Report("flows-qa.json", require_complete_phase=True)),
    Suite("test_blender_flow_recipes.py", GUI, "Flow recipes and Subflow nodes: interface sockets, per-use choices, reuse, "
          "recipe library copy-in and staleness with fixture providers",
          Report("flow-recipes-qa.json", require_complete_phase=True)),
    Suite("test_blender_reserved_property_names.py", BACKGROUND,
          "No property of any operator or other registered type, native or the add-on's, has a name RNA reserves "
          "(a Python keyword, or keys, values, items, get)",
          Report("reserved-property-names.json"),
          notes="Background; the add-on enabled; no account, provider or network."),
    Suite("test_blender_54_clean_set_1.py", BACKGROUND,
          "Blender 5.4 features taken early (clean set 1): workspace tabs reorder left/right, FBX imports through a "
          "collection importer and an unsupported handler is refused, pose bones selected by deform, Select Mirror "
          "moves only the selection, NLA sound strips, the OpenXR runtime name and Grease Pencil's linked pick and "
          "stroke/fill image users in the API",
          Report("54-clean-set-1.json"),
          notes="Background; exports and re-imports one FBX in its QA folder; no account, provider or network."),
    Suite("test_blender_export_internal_properties.py", BACKGROUND,
          "No exporter that writes custom properties (glTF extras, FBX, USD, Alembic) writes Angelo's own saved "
          "angelo_* and _angelo_* keys, held-out keys included; the person's own property is still written",
          Report("export-internal-properties.json"),
          notes="Background; real exports of a small scene it builds; no add-on of Angelo's, account or network."),
    Suite("test_blender_ik_controls.py", BACKGROUND,
          "IK controls by role on unlike humanoids: adding them moves nothing, feet and hands reach their "
          "effectors with knees bending forward, feet stay planted when the hips drop, reruns replace, controls "
          "never deform; IK/FK switch keeps the pose both ways; retargeting onto the rig follows in FK and IK; a "
          "driven limb is refused; a hidden armature stays hidden",
          Report("ik-controls.json"),
          notes="Background; procedural rigs (qa_humanoid); no account, provider or network."),
    Suite("test_blender_retarget.py", BACKGROUND,
          "Retarget by role between unlike humanoids (T/A pose, names, clavicles, root): limbs follow, hips scale, "
          "in place and root motion, feet slide no more; a turned target turns the motion; planted feet stay "
          "planted; control rig to an Unreal game rig that passes the rig check; root motion extracted; one glTF "
          "clip per action",
          Report("retarget.json"),
          notes="Background; procedural rigs and walk; no account, provider or network."),
    *MOTION_SUITES,   # native_suite_manifest_motion.py
    Suite("test_blender_game_rig_linked_source.py", BACKGROUND,
          "Make Game Rig never makes a slot in library data (W-10): a linked or overridden source action with no "
          "object slot refused by name with nothing made; use_action refuses the same and keeps the rig's action; a "
          "linked source with a slot read as it is, its pose baked and every bake kept; Extract Root Motion leaves a "
          "slotless linked clip alone and refuses a linked clip with a slot before writing",
          Report("game-rig-linked-source.json"), notes="Background; a library file written under the temp folder."),
    Suite("test_blender_game_rig_legacy_source.py", BACKGROUND,
          "Make Game Rig with a linked legacy action (an untyped slot, Blender's own file): read as it is from a "
          "strip, its slot kept untyped; as the active action with its slot unassigned, restored unassigned",
          Report("game-rig-legacy-source.json"), inputs=("lfs:tests/files/animation", "legacy_action_file"),
          options_env=("ANGELO_QA_ANIMATION_FILES",),
          notes="tests/files/animation's legacy Action file (Git LFS: a checkout of pointers fails naming the fetch, "
                "unless ANGELO_QA_ANIMATION_FILES names a folder of the real files); no account, network or GPU."),
    Suite("test_blender_game_rig.py", BACKGROUND,
          "Control rig (walk + an NLA wave, a prop bone named pelvis, a skinned mesh, moved after parenting) to "
          "game rigs: Unreal names under the Mannequin's parents with fillers, each action baked alone, mesh copy "
          "in place in its own collection, the control unchanged; Unity and Godot pass; glTF clips exactly the "
          "actions with an existing track; Unity model@clip FBX set; a multi-strip track refused",
          Report("game-rig.json"),
          notes="Background; procedural rigs (qa_humanoid); writes glb/fbx under ANGELO_QA_DIR; no network."),
    Suite("test_blender_clip_export.py", BACKGROUND,
          "Export Action Clips' clips in both formats: each lasts its own frames (strip trim and scale included), "
          "glTF and FBX carry the same clips (muted ones in neither, unique names), clip files hold the armature "
          "and only the meshes whose shape keys play, a strip's own slot, no slot added, a failed export changes "
          "nothing, hidden or excluded objects refused",
          Report("clip-export.json"),
          notes="Background; procedural rigs (qa_humanoid); writes glb/fbx under ANGELO_QA_DIR; no network."),
    Suite("test_blender_clip_export_edges.py", BACKGROUND,
          "Export Action Clips at its edges: a clip keyed before frame 0 keeps its frames in both formats, a "
          "bone-driven corrective shape key plays in its clip and the person's driver is untouched, linked and "
          "overridden armatures refused by name, a failed restore step leaves the others, subframe and long names "
          "kept, strip blend and animated influence staged, the FBX model in the first clip's first pose",
          Report("clip-export-edges.json"),
          notes="Background; procedural rigs (qa_humanoid); writes glb/fbx and a library .blend under ANGELO_QA_DIR; "
                "no network."),
    Suite("test_blender_twist_limits.py", BACKGROUND,
          "Twist limits per joint on unlike rigs (Mixamo-style, generated Rigify, a reversed hand bone, a held-out Rig "
          "from Markers character), against known ranges: a source turned past them retargets with every joint within "
          "range on the evaluated rig and the limbs following; without limits the turn is carried; narrowed, "
          "switched-off and artist IK ranges; a straight elbow's marked whole arc; the requested pose held and what a "
          "rig's constraints make of it read back and reported; unusable, incomplete or stale saved ranges refused "
          "before any change and repaired by Reset; a failed write or snapshot restored exactly; Pose Body holds "
          "twist, leaves an off-axis bone, reports an evaluated miss and reads a keyed pose at its frame; one Undo "
          "step",
          Report("twist-limits.json"),
          notes="Background; procedural rigs (qa_humanoid), Rigify's metarig, a held-out procedural character; no "
                "account, provider or network."),
    Suite("test_blender_body_pose.py", BACKGROUND,
          "Full-body posing by role on unlike humanoids: a hand past the arm's reach reaches with the feet "
          "planted, knees forward, the hips taking part, rotation modes kept; out of reach is reported",
          Report("body-pose.json"),
          notes="Background; procedural rigs (qa_humanoid); no account, provider or network."),
    Suite("test_blender_body_pose_r1.py", BACKGROUND,
          "Pose Body keeps release R1's result on every case its reviews raised (each bone's evaluated world "
          "matrix and channels to 2e-4), unless the difference is deliberate and stated",
          Report("body-pose-r1.json"),
          notes="Background; procedural rigs (qa_humanoid, qa_pose_cases); baseline recorded on the signed R1 build; "
                "no account, provider or network."),
    Suite("test_blender_rig_auto.py", BACKGROUND,
          "Rig from Markers on Rigify for standing characters from known joints (a development shape, held-out "
          "shapes, one facing +X): Rigify's rig built and every vertex weighted, the rig check's role map finds every "
          "body role within 3% of height of the true joints, the skin follows the rig, a remeshed stand-in path, a "
          "placed marker wins, refusals and a failed build leave nothing behind",
          Report("rig-auto.json"), timeout=900,   # 408-472 s measured on the Linux lane VM (2026-11-26/27).
          notes="Background; procedural characters (rig_auto_shapes); Rigify enabled for the run; no network."),
    Suite("test_blender_rig_auto_motion.py", BACKGROUND,
          "New Rig from Markers rigs on skinned characters: bilateral finger curls and wrist motion, body "
          "limits with IK and FK, editable ranges, bypass and persistence",
          Report("rig-auto-motion.json"), timeout=900, options_env=("ANGELO_QA_HAND_PREVIEW",), needs_opengl=True,
          notes="Background, bundled human meshes and Rigify, no network."),
    Suite("test_blender_rig_auto_toes.py", BACKGROUND,
          "Automatic toe chains, independent skin motion, intersections, edited stops, saved keys and game rig bakes",
          Report("rig-auto-toes.json"), timeout=900, options_env=("ANGELO_QA_TOE_PREVIEW",), needs_opengl=True,
          notes="Background, bundled human meshes and Rigify, no network."),
    Suite("test_blender_rig_auto_body_motion.py", BACKGROUND,
          "Skinned full-body poses on two generated human rigs, including bilateral joint travel, "
          "skin strain across 30 motions, foot planting, facial expressions and the return to rest",
          Report("rig-auto-body-motion.json"), timeout=900, options_env=("ANGELO_QA_BODY_PREVIEW",), needs_opengl=True,
          notes="Background, bundled human meshes and Rigify, no network."),
    Suite("test_blender_rig_auto_inputs.py", BACKGROUND,
          "Rig from Markers on the character files people have: a parent (a glTF or FBX root) kept with the mesh "
          "where it stands and the rig under it; a bone parent, an empty Armature modifier and shared mesh data "
          "refused with nothing made; the person's vertex groups and weights kept through the stand-in and a failed "
          "build; object scale 0.01 and 100 through the stand-in in bounded time; shape keys kept; a separate part "
          "named as left out",
          Report("rig-auto-inputs.json"), timeout=900, serial=True,
          notes="Background; procedural characters (rig_auto_shapes); Rigify enabled for the run; no network."),
    Suite("test_blender_rig_auto_engine.py", BACKGROUND,
          "Rig and retarget for a game engine end to end, on characters the auto-rig suites never built: auto-rig's "
          "Rigify rig weights every vertex, a walk from an unlike rig retargets onto it (limbs within 12 degrees, "
          "the skin moves, the source unchanged), game rigs for Unreal, Unity and Godot pass their rig checks with "
          "one root, and the Unreal rig's clips export one per baked action; each step timed",
          Report("rig-auto-engine.json"),
          timing_headroom=TimingHeadroom(2.0, 1.242, 1.232, "elapsed_over_estimate", "ratio"),
          notes="Background; procedural characters (rig_auto_shapes) and rig (qa_humanoid); Rigify enabled for the "
                "run; no network."),
    Suite("test_blender_wrapped_ops.py", BACKGROUND,
          "Wrapped operations as typed program kinds: Pose Body staged, committed as the operator poses, one Undo; "
          "a mesh target, a replaced operator class, an input over the bound, a failed check and an undeclared "
          "new object refused with no stage left; an undecided check stated as unverified",
          Report("wrapped-ops.json"),
          notes="Background; procedural rigs (qa_humanoid); no account, provider or network."),
    Suite("test_blender_wrapped_op_guards.py", BACKGROUND,
          "Every wrapped-operations runner guard proven by a program it refuses: operator identity and sealed tables, "
          "the measured budget (NLA, control-only rigs, other objects, two calls past a turn), the Action guards, "
          "refused and unfinished calls leaving no ID, the frame put back, and every undeclared change",
          Report("wrapped-op-guards.json"), serial=True,
          notes="Background; procedural rigs (qa_humanoid) and test operators sealed per case; no account, provider "
                "or network."),
    Suite("test_blender_wrapped_op_seal.py", BACKGROUND,
          "The wrapped-operations runner's seal, dispatch and mutation boundary (AUD-PB-01): an operator registered "
          "again or swapped inside Blender's call refused, an ID made before the call claimed by the stage, a "
          "document ID a callback made left in place and the call refused, and a worker sealing Angelo's own "
          "operators past an impostor while a confined seal writes nothing",
          Report("wrapped-op-seal.json", required_checks=(
              "reregistered_operator_refused", "dispatch_swapped_inside_the_call_refused",
              "dispatch_swap_happened_inside_the_call", "sealed_call_refuses_another_class",
              "ui_call_runs_through_the_sealed_execute",
              "handler_impostor_refused", "handler_impostor_never_ran", "price_leak_refused",
              "price_leak_claimed_by_the_stage", "handler_document_id_refused", "handler_document_id_left_and_refused",
              "late_live_reference_refused", "late_live_reference_spared", "reference_after_the_run_spared",
              "qa_overlay_refused_to_agent_code", "stale_class_refused_natively", "invoke_through_the_sealed_call",
              "exception_in_execute_refused", "exception_in_execute_prints_only_its_own_traceback",
              "exception_in_execute_releases_the_span", "run_swap_refused",
              "fake_user_made_by_the_run_is_the_stages", "reload_scripts_reseals", "reenabled_addon_reseals",
              "worker_seals_angelos_own_operators", "later_impostor_refused_never_sealed",
              "qa_overlay_refused_outside_isolation")),
          notes="Background; a procedural rig (qa_humanoid), test operators sealed per case, and one child Blender "
                "without the add-on registered; no account, provider or network."),
    Suite("test_blender_wrapped_op_ownership.py", BACKGROUND,
          "Who owns what a wrapped call allocates (AUD-PB-01 r2): the span refused to agent code and unreadable "
          "without the run's token, a lost span refused, a property callback's or another class's new ID left as the "
          "document's and the call refused, a spared material keeping its image at teardown, and a worker whose seal "
          "fails still starting with only the wrapped operations refused",
          Report("wrapped-op-ownership.json", required_checks=(
              "span_refused_to_agent_code", "sealed_call_refused_to_agent_code", "foreign_code_cannot_close_the_span",
              "lost_span_refuses_the_call", "lost_span_at_end_refuses_the_call",
              "a_dropped_owner_closes_its_span",
              "property_callback_ids_are_the_documents",
              "other_class_ids_are_the_documents", "spared_material_keeps_its_image",
              "document_kept_while_a_call_runs", "discard_after_a_tracked_id_was_deleted",
              "seal_failure_refuses_only_wrapped_calls", "partial_registration_rolled_back")),
          notes="Background; a procedural rig (qa_humanoid), test operators sealed per case, and one child Blender "
                "whose seal fails; no account, provider or network."),
    Suite("test_blender_wrapped_op_span.py", BACKGROUND,
          "The ownership span's owner, read and teardown (AUD-PB-01 Codex r7): the read refused when a data-block "
          "leaves the document while its wrappers are made, an owner dropped on another thread or a stale one never "
          "holding or closing the wrong span, a created object keeping the staged data it shares, a teardown whose "
          "recheck or inventory fails keeping everything and saying so, a driver's staged shape-key block keeping its "
          "owner, a refusal reporting an Action the document adopted (Codex r8), and a call inside the deadline's slack "
          "running",
          Report("wrapped-op-span.json", required_checks=(
              "journal_changed_between_wrappers", "journal_changed_after_the_last_wrapper",
              "journal_changed_when_a_wrapper_allocates", "owner_dropped_on_another_thread_closes_its_span", "stale_owner_never_closes_a_newer_span",
              "spared_object_keeps_its_staged_data", "unproven_recheck_keeps_every_stage_id",
              "unproven_inventory_keeps_and_reports", "shape_key_target_keeps_its_owner",
              "refusal_reports_document_adoption", "call_inside_the_slack_runs", "deadline_refuses_before_dispatch",
              "deadline_refuses_after_verification")),
          notes="Background; a procedural rig (qa_humanoid) and test operators sealed per case; no account, provider "
                "or network."),
    Suite("test_blender_document_gate_gui.py", GUI,
          "An editor Undo in a window asks the one document-replacement gate before it tears anything down: refused "
          "with the gate's words while an ownership span holds the document (no pre handler, the operator history and "
          "the document unchanged), and run once the span closes",
          Report("document-gate-gui.json", require_complete_phase=True), timeout=120,
          notes="Factory-startup GUI, isolated state; no provider, account or network."),
    Suite("test_blender_ik_rig_revisions.py", BACKGROUND,
          "A rig with Angelo's IK controls has an exact revision: a typed pose program binds and commits it with its "
          "IK constraints kept and one Undo, and a change to an IK field makes the revision stale",
          Report("ik-rig-revisions.json"),
          notes="Background; procedural rig (qa_humanoid) with IK controls; no account, provider or network."),
    Suite("test_blender_root_motion.py", BACKGROUND,
          "Root motion on Euler-keyed walks with a root: in place leaves the root alone, on the root keeps the "
          "body and a prop under the root in place, limbs and rotation modes unchanged, reruns change nothing, "
          "a 90-degree turn goes to the root",
          Report("root-motion.json"),
          notes="Background; procedural rigs (qa_humanoid); no account, provider or network."),
    Suite("test_blender_ripple_delete_report.py", BACKGROUND,
          "Ripple Delete names every unselected strip it removes, trims or splits in a warning, reports nothing when "
          "it cuts nothing, keeps every frame with Clear Ranges off, and never cuts silently on the person's path",
          Report("ripple-delete-report.json"),
          notes="Background; colour strips only, no media file; no account, provider or network."),
    Suite("test_blender_ripple_delete_default.py", BACKGROUND,
          "Ripple Delete's Clear Ranges starts off in new scenes and the startup scene (All Channels and Markers "
          "unchanged), and a saved file keeps its own setting, on or off",
          Report("ripple-delete-default.json"),
          notes="Background; saves and reopens two files in its QA folder; no account, provider or network."),
    Suite("test_blender_collision_fit.py", BACKGROUND,
          "Collision for every engine: convex-hull decomposition of an L block, a torus and a U channel within the "
          "hull and vertex budgets, covering the solid, tight, keeping the inner corner, hole and gap empty; one hull "
          "for CONVEX; one per loose part of an open mesh; reruns replace; Unreal UCX_ names",
          Report("collision-fit.json"),
          notes="Background; no account, provider or network."),
    Suite("test_blender_mirrored_bakes.py", BACKGROUND,
          "Every bake of a matrix into mesh data keeps the faces facing out under one- and three-axis and turned "
          "mirrors (collision hulls, a placed character's parts, a Media Studio model, the "
          "signed world volume, a decal mirrored by its own scale) with unmirrored controls; a "
          "zero scale is refused or flattened keeping its side (character parts, Studio assets as before); thin "
          "full-rank bases stay usable; bone parents follow Pose/Rest Position",
          Report("mirrored-bakes.json"),
          notes="Background; no account, provider or network."),
    Suite("test_blender_engine_link_open_binding.py", BACKGROUND,
          "The engine link's Open reads exactly the file its check passed: an in-project link retargeted outside while "
          "the card waits is refused; retargeted while the glTF importer runs, the held copy of the checked bytes is "
          "imported; retargeted between Open's check and Blender's read of an asset .blend, the read fails and the "
          "open document stays; unretargeted controls open",
          Report("engine-link-open-binding.json"),
          notes="Background; real glTF and .blend files in its QA folder; no account, provider or network."),
    Suite("test_blender_character_shape_keys.py", BACKGROUND,
          "Place Character carries a part's shape keys through baking its world (mirrors reverse the faces), "
          "joining, the layout's move and a garment's outside push, measured on the evaluated mesh, under one-, "
          "three-axis and turned mirrors with unmirrored controls",
          Report("character-shape-keys.json"),
          notes="Background; no account, provider or network."),
    Suite("test_blender_decal_mirrored_host.py", BACKGROUND,
          "A decal on a mirrored host (one-axis, three-axis, turned mirrors; unmirrored controls) lands on and faces "
          "out of the side shown, on a grid, a closed prism, a sphere's nearest point, a Subdivision cube and a Mirror "
          "modifier's half (its box facing the surface where it sits), also mirrored by its own scale; a decal saved before 2.3.0 on a mirrored host keeps its faces and side when reopened and refit, "
          "and one whose host is mirrored later follows the side shown",
          Report("decal-mirrored-host.json"),
          notes="Background; saves and reopens one .blend in its QA folder; no account, provider or network."),
    Suite("test_blender_collision_conventions.py", BACKGROUND,
          "Collision in each engine's form on the exported copy: Unreal UCX_<owner>_NN siblings at the same place, "
          "concave collision left out with a note; Unity _ConvexCollider_NN / _MeshCollider names; Godot unchanged",
          Report("collision-conventions.json"),
          notes="Background; saves and reopens one .blend in its QA folder; no account, provider or network."),
    Suite("test_blender_splat_mesh.py", BACKGROUND,
          "Gaussian splats (sphere, room, torus, two objects, each with faint floaters) become a closed collision "
          "mesh within budget on the surface without floater geometry, and a visual mesh with the splats' colour; "
          "the splat PLY export round-trips through Blender's importer; time per million splats recorded",
          Report("splat-mesh.json"), timeout=900,
          notes="Background; writes its own splat PLY files in its QA folder; no account, provider or network."),
    Suite("test_blender_media_drop.py", BACKGROUND,
          "Media Studio items where they land: models at a point at their GLB's size (append, link, several), "
          "references, materials, the drop operator, the menu actions, writing at once, the library off",
          Report("media-drop.json"), options_env=("ANGELO_QA_NO_OPENGL",),
          notes="Fixture GLBs and images it writes itself; no provider or network. Without OpenGL its "
                "writer runs without preview renders (they end a background Blender there)."),
    Suite("test_blender_media_drop_gui.py", GUI,
          "Media Studio items dragged like assets with real drags: into the 3D view (model under the pointer, image on "
          "an object or empty space), the Image Editor, the Outliner, the chat and Media Studio; refusals; several at "
          "once; one undo per drop; from Media Studio's own window",
          Report("media-drop-gui.json", require_complete_phase=True), event_simulate=True,
          notes="Needs the native drag (ASSET_OT_angelo_drag); fixture items, no provider, account or network."),
    Suite("test_blender_photo_drop_gui.py", GUI,
          "A photo dropped on the 3D view in Director: only Angelo's handler takes it, the card at the drop point, "
          "Make a 3D model placed at the drop point (one Undo), Escape changes nothing, material on the object under "
          "the pointer, no 3D account asks to connect, a TIFF offers material and picture only, the + menu entry",
          Report("photo-drop-gui.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          notes="A seeded 3D account and a stand-in generator (a cone GLB); no provider call, network or credit.",
          variants=(Variant("default", (), "A Meshy account"),
                    Variant("tripo", (("ANGELO_PHOTO_DROP_QA_3D", "TRIPO"),),
                            "A Tripo account: the model billed is read from the registry for any 3D provider"))),
    Suite("test_blender_flesh_gui.py", GUI,
          "Flesh in Director: the + menu's Rig > Flesh on a rigged, sitting bundled body with a seat and a hand "
          "selected, the corner card, nothing left inside the colliders, Strength and contact clicks, a new pose "
          "live, Show, each collider's x, Add Selected, no colliders, two Undos, Remove and one Undo, the card with no "
          "body; every state captured; playback fps observed",
          Report("flesh-gui.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          notes="A bundled Human Base Mesh on a fixture rig; no provider, account or network.",
          variants=(Variant("en", (), "English"),
                    Variant("de", (("ANGELO_FLESH_QA_LANGUAGE", "de_DE"),), "German: the longest labels"),
                    Variant("ar", (("ANGELO_FLESH_QA_LANGUAGE", "ar_EG"),), "Arabic: the card mirrors"),
                    Variant("narrow", (), "A narrow 1024 x 700 window", (1024, 700)),
                    Variant("scale2", (("ANGELO_FLESH_QA_SCALE", "2"),), "Resolution Scale 2x: the card follows it"),
                    Variant("scale4", (("ANGELO_FLESH_QA_SCALE", "4"),), "Resolution Scale 4x: it scrolls, not 1x"))),
    Suite("test_blender_anim_layers_gui.py", GUI,
          "Animation layers in Director: the + menu's Rig row opens the sidebar's Animation Layers panel (no object, "
          "no animation and bottom-layer states), Add puts an "
          "active Offset layer on top, a viewport key on it gives the pose while the bounce below plays, the Dope "
          "Sheet shows the active layer's channels, mute, Merge Down keeping every frame and one Undo",
          Report("anim-layers-gui.json", require_complete_phase=True), default_chat=True,
          notes="A keyed ball made by the suite; no provider, account or network.",
          variants=(Variant("en", (), "English"),
                    Variant("de", (("ANGELO_ANIM_LAYERS_QA_LANGUAGE", "de_DE"),), "German: the longest labels"),
                    Variant("ar", (("ANGELO_ANIM_LAYERS_QA_LANGUAGE", "ar_EG"),), "Arabic: right to left"),
                    Variant("narrow", (), "A narrow 1024 x 700 window", (1024, 700)))),
    Suite("test_blender_tension_map_gui.py", GUI,
          "Tension map in Director: the + menu's operator on a posed base-mesh character, the corner card, a range "
          "click, a new pose updating live, Material Preview and EEVEE reading the attribute, a simulated cloth, "
          "Remove and one Undo",
          Report("tension-map-gui.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          notes="A bundled Human Base Mesh on a test rig and a pinned cloth; no provider, account or network."),
    Suite("test_blender_studio_item_menu.py", GUI,
          "Media Studio's item menu and the Properties editor's drops: a right-click opens the menu for the item or "
          "its selection, Open in Image Editor shows the picture, a model and an image off a material slot dragged "
          "over Properties are refused with the red reason and add nothing",
          Report("studio-item-menu.json", require_complete_phase=True), event_simulate=True,
          notes="Needs the native drag (ASSET_OT_angelo_drag); fixture items, no provider, account or network."),
    Suite("test_blender_fal_trellis_gui.py", GUI,
          "TRELLIS 2 in Media Studio's 3D tab: the fal account's 3D model, a library image as its reference, the "
          "confirmation, one submit with the polygon target and the key only on fal's hosts, the GLB, Import into "
          "the scene and one Undo",
          Report("fal-trellis-gui.json", require_complete_phase=True), timeout=300, event_simulate=True,
          default_chat=True, notes="A fixture fal account and a stand-in fal (StudioJobs.transport); exports its own "
                                   "GLB with the glTF exporter; no provider call, network or credit."),
    Suite("test_blender_fal_hunyuan_gui.py", GUI,
          "Hunyuan 3D v3.6 in Media Studio's 3D tab: the fal account's 3D model, words to a model with the price on "
          "Generate and in the confirmation, one text submit with the prompt, polygon target and PBR and the key only "
          "on fal's hosts, the GLB, Import and one Undo; then one image with Textures off, the confirmation saying "
          "the prompt isn't sent, one geometry-only image submit, the price kept on each record",
          Report("fal-hunyuan-gui.json", require_complete_phase=True), timeout=300, event_simulate=True,
          default_chat=True, notes="A fixture fal account and a stand-in fal (StudioJobs.transport); exports its own "
                                   "GLB with the glTF exporter; no provider call, network or credit."),
    Suite("test_blender_fal_video_gui.py", GUI,
          "Media Studio's Video tab: the + menu's Video row opens it in its own window (Director's layout kept), the "
          "fal account's model, a library image as the first frame, the length menu, the price before Generate and "
          "in the confirmation, one image-to-video submit with the key only on fal's hosts, the finished card's "
          "picture, Add to Sequencer and one Undo",
          Report("fal-video-gui.json", require_complete_phase=True), timeout=300, event_simulate=True,
          default_chat=True, notes="A fixture fal account and a stand-in fal (StudioJobs.transport); renders its own "
                                   "clip with Workbench (needs FFmpeg); no provider call, network or credit."),
    Suite("test_blender_video_card_picture.py", BACKGROUND,
          "Media Studio's video card shows a clip as Blender shows it at every bit depth: clips the suite writes in "
          "each codec and depth the build offers (8, 10 and 12 bits a channel), the reader's kind of buffer, the "
          "colour of the clip as a movie strip, and the card picture's colour beside it; no data-block left",
          Report("video-card-picture.json"),
          notes="Needs FFmpeg (every release build has it); the Sequencer renders, so no GPU. No provider call."),
    Suite("test_blender_overlay_covers_gui.py", GUI,
          "Media Studio's notice takes every press inside it: no hit or C consent region under it, the pointer on it "
          "hovers nothing, a person's press on it where Generate is drawn without one runs nothing, its close clears "
          "it, and Generate stays whole and pressable beside it (real window presses)",
          Report("overlay-covers.json", require_complete_phase=True), event_simulate=True,
          variants=(Variant("en", (("ANGELO_OVERLAY_QA_LAYOUT", "clear"),),
                            "English, the default window: the notice kept clear below the columns"),
                    Variant("ar", (("ANGELO_OVERLAY_QA_LANGUAGE", "ar_EG"), ("ANGELO_OVERLAY_QA_LAYOUT", "clear")),
                            "Arabic: Studio mirrors"),
                    Variant("short", (("ANGELO_OVERLAY_QA_LAYOUT", "over"),),
                            "A short Studio (its area split to 300 px): the notice over the columns' bottom")),
          notes="Fixture connection only (no key, network or provider call); a Generate confirmation is cancelled."),
    Suite("test_blender_studio.py", GUI, "Studio canvas with synthetic events and fixture APIs",
          Report("studio-qa.json", require_complete_phase=True), event_simulate=True),
    Suite("test_blender_studio_assets.py", BACKGROUND,
          "Media Studio as a Blender asset library: the Preferences entry (added once, renamed, removed, a preference "
          "read), the real background writer's Object, Collection and Material assets, size, base, one-way sync",
          Report("studio-assets.json"), options_env=("ANGELO_QA_NO_OPENGL",),
          notes="Fixture GLBs and images it writes itself; no provider or network. Without OpenGL its "
                "writer runs without preview renders (they end a background Blender there)."),
    Suite("test_blender_gltf_morph_weld.py", BACKGROUND,
          "glTF files with morph targets: Blender's import default still splits seams and now warns; Angelo's import "
          "options and model path weld them, so no seam shades apart once a shape key moves; plain files unchanged",
          Report("gltf-morph-weld.json"), notes="Fixture GLB/glTF files it writes itself (sphere, held-out torus, "
          "cylinder and a mixed file); no provider or network."),
    Suite("test_blender_studio_previews.py", BACKGROUND,
          "A Media Studio model written without its preview (the render ended the writer, forced) is written again "
          "with a real preview in the next session, once; a raising render leaves renders on",
          Report("studio-previews.json"), needs_opengl=True,
          notes="Forces the failure with ANGELO_QA_FORCE_PREVIEW_FAILURE; the retry renders, so it needs OpenGL."),
    Suite("test_blender_studio_assets_gui.py", GUI,
          "Media Studio items in the Asset Browser under Angelo Media Studio (pixels), dragged into the 3D view: "
          "the model lands under the pointer, standing on the floor, at the GLB's size; an image material onto an object",
          Report("studio-assets-gui.json", require_complete_phase=True), event_simulate=True,
          notes="Real window and simulated drags; fixture items, no provider, account or network."),
    Suite("test_blender_studio_picture_colour_gui.py", GUI,
          "Media Studio's grid shows each picture in its file's colours: mid-tone PNG, JPEG and 16-bit PNG fixtures "
          "read back from a screenshot, each channel within 4/255",
          Report("studio-picture-colour-gui.json", require_complete_phase=True),
          notes="Real window; fixture pictures, no provider, account or network."),
    Suite("test_blender_studio_export_checkpoints.py", BACKGROUND, "Large Studio export snapshot round trip",
          marker="ANGELO_STUDIO_EXPORT_CHECKPOINT_OK", serial=True),
    Suite("test_blender_survey_fixes.py", GUI, "Request-survey host defects through real staging, commit and Undo",
          Report("survey-fixes.json")),
    Suite("test_blender_survey_grading_dryrun.py", GUI, "Request-survey answer, evidence and result grading against a "
          "scripted stand-in runtime", Report("survey-grading-dryrun.json"), state_in_qa=True, harness=True,
          notes="Runs eval_live_agent_session.py on a short survey list; no provider process, network or account."),
    Suite("test_blender_team_library.py", GUI, "Team library and IP tools: real imports of every admitted format, "
          "safety scrub, Undo and uploads against the in-process fake console",
          Report("team-library-qa.json", require_complete_phase=True), event_simulate=True, harness=True,
          notes="Requires GLB, FBX, OBJ and USD importers and pxr.Sdf."),
    Suite("test_blender_team_attachment_windows.py", GUI, "Windows Team and folder attachment handoff: "
          "visible Stop ordering, packed imports and Undo/Redo, native sharing refusal and cleanup retry",
          Report("team-attachment-windows-qa.json", require_complete_phase=True,
                 expected_fields=(("suite", "test_blender_team_attachment_windows"), ("platform", "win32")),
                 required_checks=WINDOWS_ATTACHMENT_CHECKS,
                 opt_in_checks=(WINDOWS_ATTACHMENT_FAULT_OPTION, WINDOWS_ATTACHMENT_FAULT_CHECKS),
                 one_file_fault_hooks=WINDOWS_ATTACHMENT_FAULT_HOOKS),
          event_simulate=True, harness=True, platforms=("win32",),
          platform_reason="The held-file and held-directory checks require Win32 handles and sharing errors.",
          options_env=(WINDOWS_ATTACHMENT_FAULT_OPTION,),
          notes="Offline full-feature build. Set ANGELO_QA_REQUIRE_ONE_FILE_ENCODE_FAILURE=1 on a WITH_GTESTS build "
                "to require Team encode, publication and terminal recovery fault checks."),
    Suite("test_blender_turn_context.py", BACKGROUND, "Turn context v2 ordering, revisions and change feed",
          Report("results.json", "completed"), harness=True),
    Suite("test_blender_view_motion_blur.py", GUI, "MATERIAL and LIT views of a scene with motion blur on: "
          "each view of a call equals its drawing alone, the result says blur is left out, settings unchanged",
          Report("results.json")),
    Suite("test_blender_view_observation.py", GUI, "angelo_view pixels, cache and artist-state restoration",
          Report("results.json")),
    Suite("test_blender_view_camera.py", GUI, "Free cameras equal to an equal scene camera (perspective, "
          "orthographic, straight down), reference pairs (PNG and JPEG, landscape and portrait), six pairs a call, "
          "blur, strips, WEIGHT, VALIDATION refusals, bounded memory, and every call leaving the document, "
          "viewports and data-blocks unchanged", Report("results.json"), timeout=600),
    Suite("test_blender_view_outline_shapes.py", GUI, "OUTLINE against Blender's own drawing of every kind of "
          "shape (a torus's hole, Geometry Nodes instances, dense, sparse and particle hair, a mesh beside hair, an "
          "empty hair object), DEPTH against Blender's ray cast, a 1,024 pair delivered, the GPU depth state put "
          "back, clip planes with a box out of frame and hair near the camera, every call read-only",
          Report("results.json"), timeout=300),
    Suite("test_blender_goal_gui.py", GUI,
          "A goal held across turns in Director Mode: the + menu's Goal row, the chip and its card, a real loop over "
          "the stand-in codex (Angelo's round sent as its own request, two unchanged rounds end it stalled, nothing "
          "more sent), a draft holding a round, Stop goal, and the chip and card in five languages",
          Report("goal-gui.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS, timeout=300),
    Suite("test_blender_context_folder_script_gui.py", GUI,
          "A folder attached as context is still read after an agent script has run, in Director: one folder outside "
          "the temporary folder attached through + > Folder as context… and Blender's file browser, a script approved "
          "on its card, then LIST, READ, SEARCH and VIEW of the folder by stand-in turns",
          Report("context-folder-script-gui.json", require_complete_phase=True), event_simulate=True,
          default_chat=True, timeout=360, platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS,
          notes="The stand-in codex app-server (fake_provider_cli.py) makes scripted tool calls; no account, network "
                "or inference."),
    Suite("test_blender_chat_workspace_gui.py", GUI,
          "Each chat's own folder in Director: the default chat's script writes its own folder and a second chat's "
          "can't read or rewrite it; the folder every chat shared before is moved out of reach, and one person-only "
          "card says so with a title, one line, Open Earlier Files (a real click opens it) and a close button (a "
          "real click hides it for good), drawn in English, Arabic, German and a narrow chat. Delete uses distinct "
          "messages for temporary and permanent workspace holds",
          Report("chat-workspace-gui.json", require_complete_phase=True), event_simulate=True,
          default_chat=True, timeout=240,
          variants=(Variant("default", (), "The default window"),
                    Variant("small", (), "A small 1024 x 700 window", (1024, 700)))),
    Suite("test_blender_chat_folder_invoke_gui.py", GUI,
          "A confined INVOKE render job writes its own chat's stills and compositor passes, refuses a foreign "
          "destination, and refuses a pass in its own folder when another chat set its name",
          Report("chat-folder-invoke.json", require_complete_phase=True), timeout=300,
          notes="Small Workbench renders with the native compositor and the isolated script authority."),
    Suite("test_blender_chat_writer_recovery_gui.py", GUI,
          "Existing artist outputs survive a refused write; agent-chosen render, File Output and Geometry Nodes "
          "paths stay refused until changed, point-cache reports sync/async refusal and disk-conversion recovery, "
          "and fluid and Dynamic Paint retry after confirmation",
          Report("chat-writer-recovery.json", require_complete_phase=True), event_simulate=True,
          timeout=300, serial=True, harness=True,
          variants=tuple(Variant(case, (("ANGELO_WRITER_RECOVERY_CASE", case),), description)
                         for case, description in (
                             ("render", "Approved calls across Save As, stereo sequences, retype/pick refusal and new path"),
                             ("fluid", "Synchronous and asynchronous pre-start refusal, then fluid bake retry"),
                             ("compositor", "Refused stale pass, templated Directory retype refusal and new Directory"),
                             ("geometry", "Modifier retype refusal + new folder bake, and custom-path Delete Bake refusal"),
                             ("point", "Refused implicit cache clear in sync/async modes and disk-conversion recovery"),
                             ("paint", "Dynamic Paint reports a refused image and retries after path entry")))),
    Suite("test_blender_share_notice_director_gui.py", GUI,
          "The network share an agent script was refused, named to the person in Director: a confined script with "
          "the default chat's call key opens a file on a .invalid UNC share, the open is refused and the agent's "
          "text names no share, C records it, the chat gets one person-only card for it, drawn in English, Arabic "
          "and a narrow chat",
          Report("share-notice-director-gui.json", require_complete_phase=True), event_simulate=True,
          default_chat=True, timeout=240, platforms=("win32",),
          platform_reason="Only Windows refuses a script by its share and records which (network_shares_refused); "
                          "elsewhere no card can appear.",
          notes="No provider, account, network or inference: the share's host ends in .invalid (RFC 6761)."),
    Suite("test_blender_write_roots_card_gui.py", GUI,
          "Confined script write refusal, one-click grant card, retry success, and cross-chat isolation in Director: "
          "a confined script writing outside allowed roots is refused without leaking the folder path, a person-only "
          "card offers Allow writing in <Folder> for this chat, one click records and republishes the write grant, "
          "retrying the script succeeds in that chat, and a second chat stays refused",
          Report("write-roots-card-gui.json", require_complete_phase=True), event_simulate=True,
          default_chat=True, timeout=240,
          notes="No provider, account, network or inference; requires compiled native set_write_roots/writes_refused."),
    Suite("test_blender_context_folders_gui.py", GUI,
          "Several folders in one chat in Director: two folders attached through + > Folder as context… and "
          "Blender's file browser, the reference folder's Make working folder and back, a stand-in turn's checklist written "
          "into the working folder without a question in Auto, a write into the reference folder refused, and an "
          "update of a file that was there before waiting on its card until the person's Approve",
          Report("context-folders-gui.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          timeout=420, platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS,
          notes="The stand-in codex app-server (fake_provider_cli.py) makes scripted tool calls; no account, network "
                "or inference."),
    Suite("test_blender_plan_gui.py", GUI,
          "Plan mode in Director Mode: the + menu's Plan first row, a stand-in turn's angelo_plan PROPOSE drawing the "
          "plan card, a scripted Go, a direct Go and agent code ending planning all refused, the person's aimed press "
          "on Then and Go sending the chosen approach in Ask, Revise plan and Stop planning, the card in Japanese and "
          "Arabic", Report("plan-gui.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS, timeout=300),
    Suite("test_blender_plan_card_states_gui.py", GUI,
          "The plan card in every state for the UI/UX audit: minimal, typical and long plans, after Edit, chosen, "
          "superseded and ended, the long and chosen cards in German and Arabic, the long card and Edit in a narrow "
          "chat, Tab and Return to Go; "
          "hits inside the chat and no Go on a settled card", Report("plan-card-states.json",
          require_complete_phase=True), event_simulate=True, default_chat=True, platforms=("darwin", "linux"),
          platform_reason=POSIX_STAND_IN_CLIS, timeout=900,
          variants=(Variant("default", (), "The app's default window"),
                    Variant("small", (), "A small 1024 x 700 window", (1024, 700)))),
    Suite("test_blender_first_key_gui.py", GUI,
          "Tab, then one Return on a plan card's Go long on screen chooses it; on a Go just shown the key lands on "
          "nothing, the key's hint shows and no refusal notice, and Return once it has been on screen chooses it",
          Report("first-key.json", require_complete_phase=True), event_simulate=True, default_chat=True,
          platforms=("darwin", "linux"), platform_reason=POSIX_STAND_IN_CLIS, timeout=300,
          variants=(Variant("en", (), "English"),
                    Variant("de", (("ANGELO_FIRST_KEY_LANGUAGE", "de_DE"),), "German"),
                    Variant("ar", (("ANGELO_FIRST_KEY_LANGUAGE", "ar_EG"),), "Arabic: the card mirrors"),
                    Variant("narrow", (), "A narrow 1024 x 700 window", (1024, 700)))),
    Suite("test_blender_chat_tab_reach_gui.py", GUI,
          "Tab from the message box reaches a tall plan card's Go with this scrolled out of view, the transcript "
          "scrolls it in with its focus ring, and Return chooses it", Report("chat-tab-reach.json",
          require_complete_phase=True), event_simulate=True, default_chat=True, platforms=("darwin", "linux"),
          platform_reason=POSIX_STAND_IN_CLIS, timeout=300,
          # A small window: in the default one the long card's first Go with this fits on screen, so Tab would prove
          # nothing about a control out of view (first run, 2026-11-27: off_screen_before false).
          variants=(Variant("small", (), "A small 1024 x 700 window", (1024, 700)),)),
    Suite("test_blender_plan_overflow_keys_gui.py", GUI,
          "Native WM keyboard ticket timing in opened popovers: immediate Return on a newly revealed unshielded "
          "Select model row (< 300 ms) vs SHIELD_SECONDS delay on arrow-focused folded Revise plan and Stop rows "
          "in + > This chat", Report("plan-overflow-keys.json", require_complete_phase=True), event_simulate=True,
          timeout=180),
    Suite("test_blender_goal_measure.py", GUI, "A held goal's host measurement: a drawn reference disc against a "
          "cube (pi / 4) and a sphere (0.95 or more), target rules resolved per measurement (an object added later, a "
          "collection, one off camera, a frame-filling backdrop noted, Undo between rounds), SCENE checks bound to "
          "current revisions, read-only and no file written, its time at 512 px", Report("results.json"), timeout=300),
    Suite("test_blender_view_outline.py", GUI, "Reference comparisons checked against Blender's own drawing and "
          "projection: OUTLINE matches itself, a known move and scale give Blender's projected offset and their "
          "ratio, hair silhouettes hold every projected strand point, cut-out and busy references, OVERLAY, "
          "MATCAP and CURVATURE looks, VALIDATION refusals, every call read-only", Report("results.json"),
          timeout=300),
    Suite("test_blender_render_extensions.py", BACKGROUND,
          "Add-on or script Python a render or bake would run, found in the real app without false alarms; "
          "keyed render settings held for a job's frames; Sequencer scene strips a render reaches",
          Report("render-extensions.json"), timeout=180, autoexec_preference=True,
          notes="A tiny Cycles CPU render of one frame; no provider, account or network."),
    Suite("test_blender_render_samples.py", GUI,
          "Render-layer sample ceilings, restoration and actual background-job dispatch",
          Report("render-samples.json"), marker="ANGELO_RENDER_SAMPLES", timeout=180),
    Suite("test_blender_rendered_view.py", GUI, "What angelo_view shows of the scene's own lights, world and volumes "
          "against Blender's render of the same camera: the gap of the viewport shadings, RENDERED looks with "
          "EEVEE and Cycles, both runtimes' image hand-off and a finished job's image",
          Report("rendered-view.json", require_complete_phase=True), timeout=600,
          notes="Real EEVEE and Cycles (CPU) renders of tiny scenes; stand-in conversation, no provider or account."),
    Suite("test_blender_rendered_view_pixels.py", GUI, "The pixels each runtime is handed by a rendered picture: "
          "planted defects (a wrong light, a missing sky, a transparent film, an over-exposed frame, a small "
          "defect in a region), the render window's colours, OpenEXR, 16-bit and half-transparent files, one frame "
          "of an animation job, and an edit after a look",
          Report("rendered-view-pixels.json", require_complete_phase=True), timeout=600,
          notes="Real EEVEE and Cycles (CPU) renders of tiny scenes and planted picture files; no provider or account."),
    Suite("test_blender_view_wait.py", GUI, "A real render job is started, waited for inside the turn and looked at; "
          "a job too long for the turn is an answer, and Cancel and Stop do what they say",
          Report("view-wait.json", require_complete_phase=True), timeout=600,
          notes="Real Cycles (CPU) still jobs of a slow tiny scene; stand-in conversation, no provider or account."),
    Suite("test_blender_job_output_views.py", GUI, "One output of a production job in the pixels each runtime is "
          "handed: a baked normal map and a position map without a view transform, one stereo view, one File "
          "Output item, one frame of one view, one UDIM tile, each with a planted defect, and the refusals",
          Report("job-output-views.json", require_complete_phase=True), timeout=600,
          notes="Real Cycles (CPU) bakes and EEVEE renders of tiny scenes; stand-in conversation, no provider or account."),
    Suite("test_blender_view_sources.py", GUI, "Pictures beyond the viewport in the pixels each runtime is handed: "
          "an Image's painted, baked and data pixels, a UV layout over its texture, vertex weights and a colour "
          "attribute, the window and one editor with a planted secret greyed out, Depth, Normal and Cryptomatte "
          "passes of an F12, and a motion strip, with an unloaded image file never loaded and nothing in the "
          "scene, editors or viewport changed",
          Report("view-sources.json", require_complete_phase=True), timeout=600,
          notes="Tiny in-memory images and meshes and one small EEVEE render; stand-in conversation, no provider "
                "or account."),
    Suite("test_blender_external_window_gui.py", GUI, "An app's MATERIAL and LIT looks on cold shaders, a look "
          "failing mid-capture and the window picture change no data-block, the unsaved flag, Undo, shading, "
          "selection or mode; the window picture draws only its 3D viewports",
          Report("external-window.json", require_complete_phase=True), timeout=300,
          notes="A fresh material per run, so EEVEE compiles its shaders during the looks. No provider or account."),
    Suite("test_blender_rendered_view_safety.py", GUI, "A RENDERED look leaves the scene, settings, preferences, "
          "Render Result and files as they were, stays inside its time budget, and stops on Cancel",
          Report("rendered-view-safety.json", require_complete_phase=True), timeout=600,
          notes="Real render jobs on tiny scenes; a file load at the end. No provider or account."),
    Suite("test_blender_undo_unlinked_pointers.py", BACKGROUND, "Memfile Undo's in-place ID swap keeps the pointers "
          "lib-linking still resolves (a World lost on Redo)",
          Report("undo-unlinked-pointers.json"), platforms=("darwin",),
          platform_reason="Calls BKE_lib_id_swap_full through ctypes; only the macOS executable exports it "
                          "(Linux hides symbols with a version script, Windows exports none).",
          notes="Deterministic: builds the address coincidence the real trigger leaves to the allocator. "
                "stress_blender_world_redo.py repeats the real Redo."),
    Suite("test_blender_linked_packed_redo.py", BACKGROUND, "Undo and Redo of a linked asset whose data uses packed "
          "linked data (a node group, a mesh, an image), and of a packed brush Undo keeps: Blender lives through it "
          "and the link returns as it was",
          Report("linked-packed-redo.json"),
          notes="Blender's own Undo, the add-on disabled first. Plain 5.2.3 and 5.3.0 died in the dependency "
                "graph's build on Redo: Undo freed the packed data and kept the linked data that used it (and "
                "freed a kept packed brush's library). The linked-only cases are the control and run first, since "
                "a crash ends the process."),
    Suite("test_blender_linked_packed_undo_chains.py", BACKGROUND, "Undo and Redo keep valid the packed linked data "
          "that kept linked data uses: relinked after a purge (same and changed asset), nested and cross-library "
          "chains, ID property and driver references, an archive library stored without the datablock",
          Report("linked-packed-undo-chains.json"),
          notes="Blender's own Undo, the add-on disabled first. Companion of test_blender_linked_packed_redo.py. "
                "Every state is evaluated and written; packed counts, libraries and duplicates are compared. Each "
                "case runs in a child Blender under Undo's log, which must show the keep paths it exists for."),
    Suite("test_blender_linked_packed_undo_data.py", BACKGROUND, "Undo keeps linked objects with their own packed "
          "object data whole: an armature with its pose, a mesh with its shape key, a mesh with its material slots, "
          "relinked after a purge (same and changed asset, libraries removed)",
          Report("linked-packed-undo-data.json"),
          notes="Blender's own Undo, the add-on disabled first. The object must keep the very data it was linked "
                "with, never one merely of the same name or content (pose channels point into its bones). Full-read "
                "cases (legacy undo, an asset import); each case in a child Blender, its keep paths checked in "
                "Undo's log."),
    Suite("test_blender_packed_link_same_second.py", BACKGROUND, "An asset file changed within the same second is a "
          "new version: linking from it packed takes the new content (copied with another size, copied with the "
          "same size and time, written by Blender)",
          Report("packed-link-same-second.json"),
          notes="Blender's packed data dedupe by deep hash, whose file hash was cached by path and modification "
                "time in whole seconds (id_hash.cc). Upstream candidate."),
    Suite("test_blender_particle_object_delete.py", BACKGROUND, "An object with several particle systems deleted "
          "together with their settings (removed, purged, linked packed): nothing reads freed memory",
          Report("particle-object-delete.json"),
          notes="Proves the fix only under AddressSanitizer (a release build reads the freed settings silently). "
                "Upstream candidate."),
    Suite("test_blender_w25_shapekeys.py", BACKGROUND,
          "W2.5 Shape Key Toolkit in Blender: read-only audit, cross-mesh native driver sync with depsgraph vertex "
          "deformation and Undo rollback, safe cleanup protecting Basis and animated/driven keys, batch ops and "
          "category sorting, interactive operators with JSON preset save/load, and legacy shape_key_add/value parity",
          Report("results.json"), timeout=240, notes="No provider, account, or network."),
    Suite("test_blender_w2_modeling.py", BACKGROUND, "Semantic face/edge selectors, object_align, mesh_section, "
          "mesh_clearance, MANIFOLD batched mesh_boolean with coplanar cleanup and rollback, PIPE primitive, "
          "linear/radial patterns, forgiving aliases and incremental delta turn context",
          marker="ANGELO_W2_MODELING_TEST_OK",
          timing_headroom=TimingHeadroom(1.0, 0.334, 0.358, "batched_over_seq_ms", "ratio")),
    Suite("test_blender_w25_anime.py", BACKGROUND, "Native Blender 5.3 NPR/ColorRamp shader nodes and 6 stylized "
          "anime production ops (cel shader, inverted-hull outline, ellipsoidal face normals, GPv3 line art, "
          "tapered hair strands, 3-point lighting) with end-to-end commit and EEVEE Next render check",
          marker="ANGELO_W25_ANIME_TEST_OK", needs_opengl=True),   # Renders with EEVEE (render.render).
    Suite("test_blender_w4_parametric.py", BACKGROUND, "Wave 4 Track W4-A parametric modeling & mesh hygiene ops: "
          "create_lathe (solid/hollow/partial/closed, pole welding, UVs), create_sweep (Bishop frames on S-curve, "
          "mitered closed frames, presets + custom profiles), mesh_cleanup (winding/doubles/loose/degenerate/"
          "custom-normals/symmetrize/auto-smooth/weighted-normal), mesh_bridge_fill (bridge/grid-fill/cap/solidify/poke), "
          "and end-to-end commit + Undo rollback safety",
          marker="ANGELO_W4_PARAMETRIC_TEST_OK", serial=True),
    Suite("test_blender_w4_placement_lookdev.py", BACKGROUND, "Wave 4 placement & look-dev native ops: 20 procedural "
          "PBR shader presets with display sync, auto-framed studio setup with cyclorama/softboxes/360 turntable, "
          "BVH surface placement (drop/lift/align/wall/miss), and geometry-safe mirror/ring/arc/stack arrange + Undo",
          marker="ANGELO_W4_PLACEMENT_LOOKDEV_OK"),
    Suite("test_blender_w4_anime_character.py", BACKGROUND, "Wave 4 Production Anime Character Pipeline: parametric "
          "base meshes (5 presets, landmarks, determinism), parallax anime eyes, BVH-cleared anime hair, mirrored 2D "
          "face SDF shader with live light tracking, zero-poke-through garment fit, quantitative QC, and transactional "
          "commit + Undo rollback",
          marker="ANGELO_W4_ANIME_CHARACTER_TEST_OK"),
    Suite("test_blender_hair_texture_gui.py", GUI,
          "Hair sidebar, simulated UV-local drag, anchored brush and cancel on tapered locks",
          Report("hair-texture-gui.json", require_complete_phase=True),
          marker="ANGELO_HAIR_TEXTURE_GUI_OK", event_simulate=True, default_chat=True, timeout=180),
    Suite("test_blender_hair_texture.py", BACKGROUND,
          "Strand texture atlas isolation, mask anchors, shader preservation, staging, Undo and packed reload",
          Report("hair-texture.json"), marker="ANGELO_HAIR_TEXTURE_TEST_OK", timeout=180),
    Suite("test_blender_stylized_hair.py", BACKGROUND, "Native Stylized Hair Toolkit: live weld/snap curve draw, "
          "F curve-to-wall quad loft, E tapered wall extrusion (4 profiles), 3D Drawing Panels, Pose Lock exact LBS "
          "rest<->posed mapping (< 0.5 mm), link-based braid arrays, EEVEE Next & Cycles anime hair highlight shader, "
          "staged scene-program commit/Undo, linked-library refusal, and HairCard/AnimeCard live scene actions",
          marker="ANGELO_STYLIZED_HAIR_TEST_OK", needs_opengl=True),   # Renders with EEVEE (render.render).
    Suite("test_blender_hair_motion.py", BACKGROUND, "Static guide construction, self-contact refusal, "
          "tip lag, neighbor projection, wind, moving obstacles, deterministic bakes and random-access playback",
          marker="ANGELO_HAIR_MOTION_TEST_OK"),
    Suite("test_blender_hair_upgrades.py", BACKGROUND, "Stylized Hair 2.4.0 upgrades: outward-safe inverted-normal "
          "BVH colliders, multi-mesh collision_objects with root_exempt_v & rigid_ring_clearance, tip-safe "
          "anime_outline, cranium-only neck-trim framing, concentric LAYER_SHELL panels, single-spine locks, "
          "closed cyclic top pole, crown_normal_mix, and HEAD_DOME + strand crevice highlight shader",
          marker="ANGELO_HAIR_UPGRADES_TEST_OK"),
    Suite("test_blender_learn_viewport_guide.py", BACKGROUND, "3D Viewport Reference & Hair Trace Guide Overlay: "
          "non-destructive angelo_coach_guide tool (SHOW/CLEAR/HAIR_PRESET/MEASURE_FIT), scalp-fitted BVH-cleared "
          "FRONT_BANGS/SIDE_LOCKS/BACK_LAYER/BRAID_PATH presets, zero .blend mutation, quantitative curve fit scoring, "
          "HairCard Trace Guide toggle, and load_pre/unregister teardown",
          marker="ANGELO_LEARN_VIEWPORT_GUIDE_TEST_OK"),
    Suite("test_blender_track1_audit_regressions.py", BACKGROUND, "Track 1 & Wave 4 native C++ fingerprint and "
          "resident stage audit regressions: strict StructRNA validation, UV pins, vertex-group attribute isolation, "
          "native budgets/deadlines, Armature/IK DAG memoization, resident stage ownership proof, and cross-scene "
          "depsgraph invalidation",
          marker="ANGELO_TRACK1_AUDIT_REGRESSIONS_OK"),
    Suite("test_blender_native_read_audit.py", BACKGROUND,
          "Native read arguments, scene and shader digests, stage ownership and staged Blender callbacks",
          marker="ANGELO_NATIVE_READ_AUDIT_OK", timeout=180),
    Suite("test_blender_cloth_refit.py", BACKGROUND,
          "Profile-free avatar clothing refit: 3 body proportions x 3 garments, rigid trim buttons, 4-bone weights, "
          "multi-pose movement-clipping detection & repair (HYBRID/CORRECTIVE_KEYS/BODY_MASK), Shape Key & Toggle "
          "export round-trip, transactional angelo_scene_program commit + Undo, and linked-data refusal",
          Report("cloth-refit.json"),
          marker="ANGELO_CLOTH_REFIT_TEST_OK", timeout=240),
    Suite("test_blender_cloth_fit_v2.py", BACKGROUND,
          "Multi-layer Clothing Fit v2: cited 9-fabric physics, simultaneous 3-layer stacked drape (0.00 mm body & "
          "inter-layer clipping), anti-leak geodesic weight isolation across sleeves & skirts, spring-bone hem tagging, "
          "extended pose battery sweep, staged cloth_refit_multilayer commit + Undo, and linked-data refusal",
          Report("cloth-fit-v2.json"),
          marker="ANGELO_CLOTH_FIT_V2_TEST_OK", timeout=240),
    Suite("test_blender_cloth_refit_v250_audit.py", BACKGROUND,
          "Clothing Autofit v2.5.0 4-way audit regression suite: native C++17 BVH parity, atomic GarmentTransaction "
          "rollback, morphed shape-key body evaluation, zero-delta facial key skip, multi-avatar Refit key preservation, "
          "one-click Restore Original, garment-only deform bone retention, stale mask clearing, IK constraint muting & "
          "unilateral L/R corrective keys, staged scan_only non-mutation, and dense-mesh native BVH benchmark",
          Report("cloth-refit-v250-audit.json"),
          marker="ANGELO_CLOTH_REFIT_V250_AUDIT_TEST_OK", timeout=240,
          timing_headroom=TimingHeadroom(12.0, 0.136, 0.35, "dense_mesh_refit_s", "s")),
    Suite("test_blender_cloth_sleeve_fit.py", BACKGROUND,
          "Sleeves follow both wrists in rest and posed meshes after single and layered avatar refits",
          Report("cloth-sleeve-fit.json"),
          marker="ANGELO_CLOTH_SLEEVE_FIT_OK", timeout=120),
    Suite("test_blender_cloth_fabric.py", BACKGROUND,
          "Fabric editor, independent layer settings, stiffness response, leather shader, live drape and DAT",
          Report("cloth-fabric.json"),
          marker="ANGELO_FABRIC_TEST_OK", timeout=240),
    Suite("test_blender_garment_studio.py", BACKGROUND,
          "Garment Studio tailored pattern workflow: end-to-end 3-layer tailored outfit (Fitted Tee + Pleated Skirt + "
          "Open Blazer) via staged angelo_scene_program, 3D surface panel draw, <= 4,500 tris/garment budget, zero "
          "non-manifold edges, zero body penetration, clean-fold proxy normals, Seam AO, rolled hems, collars, piping, "
          "rigid hardware, stylized fabric shader, PREVIEW/APPLY/Undo rollback, and linked-data refusal",
          Report("garment-studio.json"),
          marker="ANGELO_GARMENT_STUDIO_TEST_OK", timeout=240),
    Suite("test_blender_char_precision.py", BACKGROUND,
          "Character Modeling Precision Pack: BVH surface-snapped manual retopology (dots, quads, loop insert, strip "
          "extend, relax, X-mirror), staged mesh_set_flow & mesh_smart_extrude (0 non-manifold) + Undo, multi-axis "
          "pose_rbf_corrective with inverse LBS + L/R mirror, 5-view ref_board_audit IoU/gap detection, hair layer "
          "collider orientation/clearance/clamped outline/solo-explode, and linked-data refusal",
          Report("char-precision.json"),
          marker="ANGELO_CHAR_PRECISION_TEST_OK", timeout=240),
    Suite("test_blender_char_conform.py", BACKGROUND,
          "Character Conform (3D Head+Body & 2D Turnaround Silhouette Fit): rigged humanoid conform onto arbitrary "
          "target with Blink/Smile shape-key Jacobian transfer, armature bone refit, rigid-socket spherical eyeball "
          "seating, UV-matched vertex-shuffled conform, 2D Angelo_Ref_Front/Right silhouette fitting, HYBRID mode, "
          "write_as_shape_key, read-only INSPECT/DETECT_LANDMARKS, policy_deny_read/linked-data refusal, Undo/Restore, "
          "and live Character Conform card LTR/RTL <= 535 px layout",
          Report("char-conform.json"),
          marker="ANGELO_CHAR_CONFORM_TEST_OK", timeout=240),
    Suite("test_blender_rig_transfer.py", BACKGROUND,
          "Rig & Skinning Transfer (target-topology-preserving donor rig, COR helpers, correctives & joint refit): "
          "T-pose donor -> A-pose target transfer with 12 COR helpers, 8 corrective shape keys, AST scripted-to-native "
          "driver compilation (0 SCRIPTED drivers), confidence-masked part/digit-isolated harmonic weight inpainting, "
          "cross-section joint-pivot centering, interactive joint override + Refit + Undo Refit + Full Restore, "
          "built-in Studio Donor transfer, worn-garment cascade, staged PREVIEW/APPLY/Undo, linked refusal, and live "
          "RigTransferCard LTR/RTL <= 535 px layout + CharConformCard handoff",
          Report("rig-transfer.json"),
          marker="ANGELO_RIG_TRANSFER_TEST_OK", timeout=240),
    Suite("test_blender_takes.py", BACKGROUND,
          "Takes & Render Overrides v1: non-destructive Base snapshot capture/restore, camera/world/AgX/collection/"
          "clay-material/frame-range/engine overrides with zero cross-take bleed, Batch Render Marked plan & restore, "
          "staged scene_take_manage PREVIEW/APPLY/Undo rollback, and linked-scene refusal",
          Report("takes.json"),
          marker="ANGELO_TAKES_TEST_OK", timeout=180),
    Suite("test_blender_light_mixer.py", BACKGROUND,
          "Interactive Post-Render Light Mixer + Procedural Gobos/IES: automatic Cycles Light Groups, linear multi-pass "
          "EV/tint/solo/mute compositing, Push to Scene Lights & baseline reset, all 8 procedural shader-node Gobo/IES "
          "projectors, staged light_mixer_adjust & light_gobo_ies PREVIEW/APPLY/Undo rollback, and linked-scene refusal",
          Report("light-mixer.json"),
          marker="ANGELO_LIGHT_MIXER_TEST_OK", timeout=180),
    Suite("test_blender_animator_pack.py", BACKGROUND,
          "Animator Tactile Pack: zero-pop CHILD_OF space switching (< 0.1 mm trajectory pop across WORLD/BONE/OBJECT), "
          "Action Layer per-bone F-Curve masking, 3D motion-trail sampling & direct knot nudging, 3D onion-skin mesh "
          "ghosting capture/overlay, auto-generated 2D Rig Picker selection, staged PREVIEW/APPLY/Undo & linked refusal",
          Report("animator-pack.json"),
          marker="ANGELO_ANIMATOR_PACK_TEST_OK", timeout=180),
    Suite("test_blender_volume_array.py", BACKGROUND,
          "Volume Builder SDF + Parametric Array + Metric UV + 2.5D Snap: manifold SDF CSG UNION/DIFFERENCE + smooth "
          "& dilate, Grid/Radial/Spline/Phyllotaxis arrays, 1:1 Real-World Map Size UV calibration, plane-locked 2.5D "
          "surface snap, staged PREVIEW/APPLY/Undo rollback, and linked-mesh refusal",
          Report("volume-array.json"),
          marker="ANGELO_VOLUME_ARRAY_TEST_OK", timeout=180),
    Suite("test_blender_shelves_migrator.py", BACKGROUND,
          "Custom Shelves / Pie Menu Editor & Workflow Migrator Coach: JSON persistence round-trip, closed safe "
          "operator allowlist enforcement refusing grant/script operators, dynamic ANGELO_MT_custom_pie registration, "
          "angelo.shelf_run_item execution & refusal, and Workflow Migrator Coach lookups",
          Report("shelves-migrator.json"),
          marker="ANGELO_SHELVES_MIGRATOR_TEST_OK", timeout=180),
    Suite("test_blender_wrinkle_maps.py", BACKGROUND,
          "Dynamic Wrinkle & Tension Maps: live zero-Python Geometry Nodes edge-strain tension modifier responding "
          "to real Armature elbow bend and facial expression shape keys, physics-simulated & shape-key tangent-space "
          "Normal_Rest/Compress/Stretch + Wrinkle_AO + RGBA region mask baking, live shader wiring, PNG+JSON game "
          "export pack, staged PREVIEW/APPLY/Undo rollback, and linked-mesh refusal",
          Report("wrinkle-maps.json"),
          marker="ANGELO_WRINKLE_MAPS_TEST_OK", timeout=180),
    Suite("test_blender_v250_cards_ux.py", BACKGROUND,
          "v2.5.0 Cards & Live UI/UX: real Blender 5.3 launch, LTR/RTL layout (<= 535 px), bespoke icons, Undo "
          "safety, and end-to-end live actions for all 8 v2.5.0 cards (Garment Studio + Wrinkles + Folds, Character "
          "Precision Hair Layers, Takes, Light Mixer Tint/Gobo, Animator Pack Space/Ghosts/Picker, Volume & Array, "
          "Custom Shelves/Pie Editor, Clothing Refit Multi-Layer UI, and Fold Draw non-destructive RMB)",
          Report("v250-cards-ux.json"),
          marker="ANGELO_V250_CARDS_UX_TEST_OK", timeout=180),
    Suite("test_blender_garment_pattern_retopo.py", BACKGROUND,
          "Full Garment Pattern I/O, Tailoring Edits, 2D Flat Cloth Retopo, Procedural Body-Shell Garments, "
          "Unified Cloth/Soft-Body DAT Physics, ST-kNN VT/EE Collision, Wrinkle Region Masks & Frame Bake, "
          "Bevel Selected Folds, and staged PREVIEW/APPLY/Undo across all 4 new verbs",
          Report("garment-pattern-retopo.json"),
          marker="ANGELO_GARMENT_PATTERN_RETOPO_TEST_OK", timeout=240),
    Suite("test_blender_tactile_puppet_pose.py", BACKGROUND,
          "Live Tactile Hand Feel contour grasping across Suzanne/torus/cone/sphere/cube on multi-mesh rigs, "
          "Full-Body Puppet Posing (16-slot constraints, torso avoidance, Look-At, foot contact, Fit Ground, "
          "Plant Feet Between Keys, Mirror Paste, Breakdown/Push/Relax/Blend tweening) & staged PREVIEW/APPLY/Undo",
          Report("tactile-puppet-pose.json"),
          marker="ANGELO_TACTILE_PUPPET_POSE_TEST_OK", timeout=180, needs_opengl=True),
    Suite("test_blender_deformable_gpu.py", BACKGROUND,
          "Native Apple Metal GPU + Accelerate AMX + portable C++17 Deformable Physics Engine and bundled "
          "113,574-parameter Apache-2.0 learned optimizer: 3-way NumPy/Accelerate/Metal parity, cloth + body BVH + "
          "DAT collision, soft-attach neural parity, plasticity/tearing, coarse-mesh broadphase, LiveDrapeSession GPU, "
          "Metal/CUDA meshlet-knn recall and 10K–50K cloth benchmarks, and staged deformable_physics_sim PREVIEW/APPLY/Undo",
          marker="DEFORMABLE_GPU_ALL_PASSED", timeout=240, serial=True),
    Suite("test_blender_pattern_graph_gpu.py", BACKGROUND,
          "Orthotropic directional + Kawabata (KES) non-linear Metal GPU/CPU/NumPy cloth & zipper parity, "
          "declarative 2D pattern-graph garments (11-panel 2-fabric Pullover Hoodie, custom polygons, internal lines, "
          "buttons, zippers, seam puckering, snapshots) via garment_pattern_graph, and live 2D Pattern CAD Editor GPU session",
          Report("pattern-graph-gpu.json"),
          marker="ANGELO_PATTERN_GRAPH_GPU_TEST_OK", timeout=240),
    Suite("test_blender_org_file_rules.py", BACKGROUND,
          "Your organization's file rules in compiled C++ _bpy._angelo_guard: Angelo DeniedReadFolders, Codex "
          "requirements.toml, and Claude Code managed-settings.json enforced across confined open/listdir/symlink/"
          "hardlink/glob/rename/bpy.data.texts.load, FileWorkspace, context folders, and attachments",
          Report("org-file-rules.json"),
          marker="ANGELO_ORG_FILE_RULES_TEST_OK", timeout=180),
    Suite("test_blender_blockout_video.py", BACKGROUND,
          "Multi-Pass 3D Blockout Reference Video Guide Exporter: Clay, deterministic Color-ID, flicker-free "
          "linear Depth, Camera-Space Normal, and multi-cue Edge passes + H.264 MP4 + manifest.json + Cycles CPU "
          "fallback + staged blockout_video_render PREVIEW/APPLY/Undo",
          Report("blockout-video.json"),
          marker="ANGELO_BLOCKOUT_VIDEO_TEST_OK", timeout=240),
    Suite("test_blender_angelo_server.py", BACKGROUND,
          "Warm stateless angelo-server HTTP & worker pool: /health, /capabilities, /v1/scene-program, "
          "/v1/cloth-sim, /v1/blockout-render, strict per-job scene isolation & path confinement",
          Report("angelo-server.json"),
          marker="ANGELO_ANGELO_SERVER_TEST_OK", timeout=240),
    Suite("test_blender_realtime_fur.py", BACKGROUND,
          "UV fur on skinned meshes, slot restoration, conversion, save/reload and Unity and Godot GLB read-back",
          Report("realtime-fur.json"), timeout=180),
    Suite("test_blender_surface_effects.py", BACKGROUND,
          "Surface Effects on shared meshes, active slots, tuft bounds, Undo, saved controls and rendered swatches",
          Report("surface-effects.json"), gui_superset=True, needs_opengl=True, timeout=180),
    Suite("test_blender_pbr_openpbr.py", BACKGROUND,
          "Layered 3D PBR Painting + OpenPBR Surface + MaterialX .mtlx I/O + Native POM & Swatches: "
          "UV support map baking, Smart Material + paint compositing, OpenPBR presets, MaterialX XML roundtrip, "
          "ray-marched POM node group, EEVEE swatch PNG render, and staged PREVIEW/APPLY/Undo rollback",
          Report("pbr-openpbr.json"),
          marker="ANGELO_PBR_OPENPBR_TEST_OK", timeout=180),
    Suite("test_blender_mograph_fields.py", BACKGROUND,
          "Universal Fields Stack + Motion Graphics Cloner & Effectors + Voronoi 3D Fracture + Motion Tracer "
          "+ 3D Motion Text on Geometry Nodes, with staged PREVIEW/APPLY/Undo verification",
          Report("mograph-fields.json"),
          marker="ANGELO_MOGRAPH_FIELDS_TEST_OK", timeout=180),
    Suite("test_blender_pro_scene.py", BACKGROUND,
          "Transformable Group Objects, Collection Modifiers, Live Primitives (Gear/Stairs/Capsule), "
          "Instanced Modifier Sync, Multi-Object Property Editing & Pro Spline Toolkit (Offset/Fillet/Resample/Boolean 2D)",
          Report("pro-scene.json"),
          marker="ANGELO_PRO_SCENE_TEST_OK", timeout=180),
    Suite("test_blender_skin_voxel.py", BACKGROUND,
          "Geodesic Voxel Skin Binding (zero air-gap bleed between close limbs), Non-Destructive Skin Weight Layers "
          "(ADD/OVERRIDE/MIRROR_X/BAKE), Cached Timeline Playback & server_worker GEODESIC_VOXEL rig export",
          Report("skin-voxel.json"),
          marker="ANGELO_SKIN_VOXEL_TEST_OK", timeout=180),
    Suite("test_blender_v27_physics_char.py", BACKGROUND,
          "v2.7.0 Unified Multi-Physics (cloth+tearing+XPBD strands+rigid), Material-Aware Fracture (wood/concrete "
          "bonds+interior UVs), Local Neural Deformer (train/eval/export), Hair/Feather Groom & Creature Auto-Rig",
          Report("v27-physics-char.json"),
          marker="ANGELO_V27_PHYSICS_CHAR_TEST_OK", timeout=180),
    Suite("test_blender_mesh_to_hair.py", BACKGROUND,
          "v3.0.0 Mesh-to-Hair Groom (Tripo green-mannequin chroma-key split, cranial growth zone, geodesic "
          "macro-locks, native Hair Curves + GPU GeoNodes children + Principled Hair BSDF, Hair Cards & Undo)",
          Report("mesh-to-hair.json"),
          marker="ANGELO_MESH_TO_HAIR_TEST_OK", timeout=180),
    Suite("test_blender_v27_world_cad.py", BACKGROUND,
          "v2.7.0 Hydraulic/Thermal Terrain Erosion (Flow/Cliff/Sediment), NavMesh Crowd Sim, Sculpt Layers, "
          "Seamless 4D-Torus Procedural Textures, AST Math GeoNodes, Attribute Heatmap/Arrows & Native CAD Import",
          Report("v27-world-cad.json"),
          marker="ANGELO_V27_WORLD_CAD_TEST_OK", timeout=180),
    Suite("test_blender_v30_fluids_usd.py", BACKGROUND,
          "v3.0.0 Sparse 3D Smoke/Fire Volume, Coupled PBF Liquid Surface Meshing, Field Particles, Native pxr.Usd "
          "OpenUSD Stage Authoring (Sublayers/Variants/Payloads/Non-Destructive Overs), Batch Flows & Engine Assets",
          Report("v30-fluids-usd.json"),
          marker="ANGELO_V30_FLUIDS_USD_TEST_OK", timeout=180),
    Suite("test_blender_v30_anim_comp.py", BACKGROUND,
          "v3.0.0 Dynamic Soft-Tissue Flesh Inertia & Sliding, Blender 5.3 Slotted Action Time Editor (Root-Motion "
          "Stitch/Time-Warp), Heavy-Scene Proxy & Sparse Undo, and Deep EXR Multi-Hit + Compositor .chan Exchange",
          Report("v30-anim-comp.json"),
          marker="ANGELO_V30_ANIM_COMP_TEST_OK", timeout=180),
    Suite("test_blender_gpu_sim_kernels.py", BACKGROUND,
          "Native Metal / CUDA / C++17 GPU compute kernels (intern/angelo_gpu_sim): Smoke/Fire Navier-Stokes, "
          "PBF/SPH Liquid with triangle colliders, Hydraulic/Thermal Terrain Erosion & 4D-Torus Procedural Textures",
          Report("gpu-sim-kernels.json"),
          marker="ANGELO_GPU_SIM_KERNELS_TEST_OK", timeout=180),
    Suite("test_blender_v300_cards_gui.py", GUI,
          "Windowed GUI verification of all 10 Angelo v2.6-v3.0 corner cards (LTR + Arabic RTL bounds, hits, "
          "close buttons, and framebuffer screenshots under --no-window-focus --enable-event-simulate)",
          Report("v300-cards-gui.json", require_complete_phase=True),
          marker="ANGELO_V300_CARDS_GUI_TEST_OK", default_chat=True, timeout=180),
    Suite("test_blender_v300_game_dev.py", BACKGROUND,
          "Game Developer Superpack: Cage PBR Baker, Silhouette LOD + Octahedral Impostor, CoACD Collision Hulls, "
          "Lightmap UV2, Texel Density, ORM Packer, Engine Preflight, Retargeter & Pivot Painter",
          marker="ANGELO_GAME_DEV_TEST_OK", timeout=180),
    Suite("test_blender_v300_arch_bim.py", BACKGROUND,
          "Architect & OpenBIM Pack: Parametric Walls/Openings/Slabs/Roofs/Stairs/Curtain Walls, IFC 4.3 I/O, "
          "NOAA Sun/Daylight Lux Study, Live Section Poche, 2D Vector SVG/DXF/PDF, BOM CSV & GIS Site/IES Lights",
          marker="ANGELO_ARCH_BIM_TEST_OK", timeout=180),
    Suite("test_blender_v300_pro_dcc.py", BACKGROUND,
          "Pro Studio Pack: Native Metal/CUDA MLS-MPM Continuum, Wedge DAG w/ SHA-256 Disk Cache, .angelo-asset, "
          "Procedural Poly Stack, 3D Modular Rail Sweep, Frustum Scatter & Animation Polish (Euler Filter/Arcs/Poses/Weights)",
          marker="ANGELO_PRO_DCC_TEST_OK", timeout=180),
    Suite("test_blender_vrm_export.py", BACKGROUND,
          "Native VRM 1.0, VRM 0.x, and VRMA export: 55-bone auto-setup, non-destructive bone/coordinate normalization, "
          "MToon shader bridge, ARKit 52 Perfect Sync expressions, spring bones, constraints, read-back & glTF re-import",
          Report("results.json"), marker="ANGELO_VRM_EXPORT_TEST_OK", timeout=180,
          notes="No provider, account or network."),
    Suite("test_blender_extra_exports.py", BACKGROUND,
          "Native 3MF, COLLADA 1.4.1 (.dae), AutoCAD DXF (3D + 2D), X3D 3.3 (.x3d), and MMD PMX 2.0 (.pmx) exports "
          "with read-back verification and zero scene mutation",
          Report("results.json"), marker="ANGELO_EXTRA_EXPORTS_TEST_OK", timeout=180,
          notes="No provider, account or network."),
    Suite("test_blender_mmd_ik_time_editor.py", BACKGROUND,
          "Native PMX 2.0/2.1 import, VMD/VPD motion/morph/camera I/O, partial-limb Arm IK, two-pass range IK/FK "
          "baking, MMD-aware 2D Rig Picker, and multi-slot Slotted-Action Time Editor LAYER_CLIPS",
          Report("mmd-ik-time-editor.json"), marker="ANGELO_MMD_IK_TIME_EDITOR_TEST_OK", timeout=180,
          notes="No provider, account or network."),
    Suite("test_blender_matsuri_improvements.py", BACKGROUND,
          "v3.0.0 Matsuri character production improvements: PNG/scene provenance, rig bind & exact shape-key diff, "
          "Pose Connector clock/NLA allow_tracks, metric Paper_mm UV stretch & inverted-cut gate, morph channel "
          "range preflight, and C++ angelo_def_multilayer_solve_stateful velocity handoff + exact-prefix checkpoints",
          Report("matsuri-improvements.json"), marker="ANGELO_MATSURI_IMPROVEMENTS_TEST_OK", timeout=180,
          notes="No provider, account or network."),
    Suite("test_blender_unreal_render.py", BACKGROUND,
          "Unreal Engine 5.9 out-of-process RenderEngine (ANGELO_UNREAL): registration, untranslated switcher entry, "
          "real glTF scene export, JSON-RPC 2.0 -AgentEditor stand-in capture, linear Render Result pixel round-trip, "
          "and clean worker teardown",
          Report("unreal-render.json"), marker="ANGELO_UNREAL_RENDER_TEST_OK", timeout=180,
          notes="Runs against a local subprocess stand-in implementing -AgentEditorCLI; no Unreal install, account, "
                "or network."),
    Suite("test_blender_hair_v330.py", BACKGROUND,
          "Angelo v3.3.0 End-to-End Stylized & Avatar Hair Studio: shared strand analysis, Strip UV rectifier & "
          "50x Flow Checker leak check, strand optimizer & shape-key refusal, L/M/S rhythm, Texture Studio v2 & "
          "colorway batch export, Auto-Rig parallel-transport Bone Roll & Sway restore, Head Refit & pinned custom "
          "shape keys, and VRChat FBX round-trip + Unity companion bundle",
          marker="ANGELO_HAIR_V330_TEST_OK", timeout=180,
          notes="No provider, account or network."),
    Suite("test_blender_hair_multiview_turnaround.py", BACKGROUND,
          "Angelo v4.0.0 Multi-View Hair Lock Tracing & Side-by-Side Turnaround Compare: N-view triangulation "
          "with partial t_range & Huber outlier resistance, open quad ribbons, curve-to-ribbon with full-body "
          "Angelo_Ref_* planes, Tag View multi-select, world-registered & unregistered bbox-aligned turnaround "
          "sheets, atomic rollback & symlink guard, isolated Cycles frame/hide_render sync, and live 2-pane split",
          marker="ANGELO_HAIR_MULTIVIEW_TURNAROUND_E2E_OK", timeout=240,
          notes="Runs brief CPU Cycles checks; no provider, account or network."),
    Suite("test_blender_image_to_pbr.py", BACKGROUND,
          "Angelo v3.3.0 Image to PBR Studio: single surface photo -> delighted Base Color, Roughness, Normal, "
          "Height/Displacement, AO (+Metallic & Seamless) via angelo_scene_program, operators, POM mode, Photo Drop "
          "1-click PBR, Retune/Inspect, PNG+ORM export, Undo/Redo, and linked-data refusal",
          marker="ANGELO_IMAGE_TO_PBR_TEST_OK", timeout=180,
          notes="No provider, account or network."),
    Suite("test_blender_char_studio_v330.py", BACKGROUND,
          "Angelo v3.3.0 Character & Textile Studio: anthropometric measurement & canonical cameras, Woodbury "
          "measurement-pinned proportion sculpt, foot/plantar/nail extremity detailing, motion-fitted <=4-bone "
          "simplex-QP skin weight reduction vs naive truncation, procedural textile PBR baking + striped hem + "
          "strain-reactive sheer + confined PNG/ORM export, garment fit-map + chord clearance, Undo and refusals",
          marker="ANGELO_CHAR_STUDIO_V330_TEST_OK", timeout=180,
          notes="No provider, account or network."),
    Suite("test_blender_v400_foot_contact.py", BACKGROUND,
          "Angelo v4.0.0 Dynamic Ground-Contact Foot Deformation: SPLIT_4 & COMBINED Heel/Ball/Arch/Toe Splay "
          "BlendShapes, zero-Python Blender C simple-expression floor-proximity drivers, bilateral step-cycle "
          "Slotted Action baking, MIT Unity/Godot/Unreal/Three.js runtime export, PREVIEW isolation, and REMOVE",
          marker="ANGELO_FOOT_CONTACT_V400_TEST_OK", timeout=180,
          notes="No provider, account or network."),
    Suite("test_blender_char_studio_card_gui.py", GUI,
          "The Character Studio card in Director: opened from the + menu (Model -> Character Studio) on CC0 "
          "body_female_stylized, clear of overlays, Measure Tapes + Frame View, Proportions/Extremity/Textile "
          "disclosures, live Textile PBR bake, 1.5x UI scale fit check, and Done close with screenshots",
          Report("char-studio-card-gui.json", require_complete_phase=True), timeout=240, event_simulate=True,
          default_chat=True, notes="No provider, account or network."),
    Suite("test_blender_hair_hm.py", BACKGROUND,
          "Angelo v3.3.0 Anime Hair HM & Live Ring Studio: proxy-free arbitrary-mesh hair normals & per-strand fix, "
          "multi-channel HM shadow/shift/cavity map, live multi-layer Ring editor & in-place slider updates, "
          "autoexec-safe 3D light gizmo drivers, upgraded Hair Texture v1 (blend modes, HSV Adjust, jagged HM strokes, "
          "ALBEDO_FEED), staged hair_hm_studio commit/rollback, Undo/Redo, and VRChat/lilToon HM bundle export",
          marker="ANGELO_HAIR_HM_TEST_OK", timeout=180,
          notes="No provider, account or network."),
    Suite("test_blender_fracture_damage.py", BACKGROUND,
          "Angelo v3.3.0 Procedural Fracture & Edge Damage: CC0 bundled Geometry Nodes loader & deduplication, "
          "Auto PCA cuts, Manual live 3D cut-plane gizmo, Interior Detail relief, SDF Edge Damage + Harden Boundary + "
          "Min-Z ground mask, open-mesh refusal & auto_solidify recovery, WeightedNormal finishing, Bake to Shards + "
          "Active Rigid Body physics, staged angelo_scene_program commit/rollback, Undo/Redo, and linked-data refusal",
          marker="ANGELO_FRACTURE_DAMAGE_TEST_OK", timeout=180,
          notes="No provider, account or network."),
    Suite("test_blender_base_mesh_downloads.py", BACKGROUND,
          "Angelo v3.3.0 on-demand high-Multires Human Base Meshes: startup fixed_folders registration, write-only "
          "script confinement refusal, Send download guard, loopback HTTP download + SHA-256 verification into user "
          "cache, asset_start.place with Multires intact, and tampered-cache refusal",
          marker="ANGELO_BASE_MESH_DOWNLOADS_TEST_OK", timeout=180,
          notes="Loopback mirror only; no provider, account or external network."),
    Suite("test_blender_v330_wave2_e2e.py", BACKGROUND,
          "Angelo v3.3.0 Coding-Agent Wave 2A/2B/2C E2E: glTF data: and OBJ/MTL confinement, canonical asset_import, "
          "post-verify asset_export with atomic disk rollback, texture_bake hydration, channel-scoped lossless drivers, "
          "zero-leak BOOLEAN(COLLECTION), live GN spoof refusal, local VOXEL remesh, mesh_loop_cut provenance, "
          "read-only frame_range unkeyed-edit refusal, and AngeloShim v2 conflict preservation",
          marker="ANGELO_V330_WAVE2_E2E_TEST_OK", timeout=180,
          notes="No provider, account or network."),
    Suite("test_blender_ffmpeg_perf.py", BACKGROUND,
          "Native FFmpeg hardware/SIMD encode & decode parity, fallback safety (lossless 4:4:4, CBR, small/odd "
          "dimensions, non-multiple-of-16 SIMD tails), and 1080p H.264/HEVC speedup benchmark",
          marker="ANGELO_FFMPEG_PERF_TEST_OK", timeout=300, serial=True,
          notes="No provider, account or network."),
    Suite("test_blender_jewelry_studio.py", BACKGROUND,
          "Jewelry Studio end-to-end: single-program $alias millimeter ring/gem/prong/halo/engrave/preflight "
          "chaining, Cycles spectral dispersion & Ruby absorption, RESIZE/SEAT_CUT/JEWELRY_MACRO/BOM/STL/3MF/"
          "Rhino .3dm v7 + Undo, castability across all 6 profiles & heads/bezels, scale invariance & card actions",
          marker="ANGELO_JEWELRY_STUDIO_SUITE_PASSED", timeout=240,
          notes="No provider, account or network."),
    Suite("test_blender_v320_baku_adoption.py", BACKGROUND,
          "v3.2.0 Baku-adoption pillars in Blender: native BVH4 clearance states & NumPy parity, UV quality batch "
          "& canonical hash invariance, multi-frame animated auto-QA, write-time strict RNA guardrails, atomic "
          "C++ file rollback & hardlink protection, and Scene QA / Compute Server UI operators",
          marker="ANGELO_V320_BAKU_ADOPTION_TEST_OK", timeout=240,
          notes="No provider, account or network."),
    Suite("test_blender_v320_sequence_farm_nle.py", BACKGROUND,
          "v3.2.0 Blockout Video FrameStore sparse reuse, corrupt-frame repair, and fast MP4 stitch",
          marker="ANGELO_V320_SEQUENCE_FARM_NLE_TEST_OK", timeout=240,
          notes="Cycles on the CPU at 160 x 120, 1 sample; no provider, account or network."),
    Suite("test_blender_char_pillars_v330.py", BACKGROUND,
          "v3.3.0 Character Pillars 14-17 E2E: Handcraft 64-take NLA retargeting & flatten, Mesh-to-Hair v2 "
          "5-zone facial hair + UE5 Groom v1.5 .abc libAlembic round-trip, Live Eye Motion + capture blink "
          "preservation, char_measure CSV & support-plane lock, Portrait Skin/Iris PBR, Morph-Preserving LODs, "
          "Khronos glTF 2.0 conformance, and v330_character_commit rollback",
          Report("results.json"), timeout=240,
          notes="No provider, account or network."),
    Suite("test_blender_hair_card_studio.py", BACKGROUND,
          "v3.3.0 Hair Card Studio E2E: staged create_hair_cards (WAVY_PONYTAIL, CURLY_FADE, FROM_CURVES), "
          "read-only inspect_hair_cards, revision-checked edit_hair_cards, CURVES/SOLID/TEXTURED/TRIPTYCH view, "
          "packed atlas images, atomic Undo, UI card bridge, and verified glTF 2.0 MASK + Clearcoat + ORM GLB round-trip",
          Report("hair-card-studio.json"), marker="ANGELO_HAIR_CARD_STUDIO_TEST_OK", timeout=240,
          notes="No provider, account or network."),
    Suite("test_blender_ref_sandbox.py", BACKGROUND,
          "v3.3.0 Reference & Fold Sandbox E2E: staged ref_sandbox_stage (HANDS/TOPS/BOTTOMS), live pose-coupled "
          "cloth re-drape with wind/unbutton/Shape Key fold snapshots, roll-invariant 16-preset hand posing, "
          "Default/Notan/Line Art shading restoration, 6 studio light presets, PNG capture, atomic Undo & UI card bridge",
          Report("ref-sandbox.json"), marker="ANGELO_REF_SANDBOX_TEST_OK", timeout=240,
          notes="No provider, account or network."),
    Suite("test_blender_v400_photo_peel_e2e.py", BACKGROUND,
          "v4.0.0 Photo Peel Studio E2E: 4-corner perspective & curved-edge swatch extraction, Stitch/Stamp seamless "
          "tiling, crease-angle 3D surface/part painting with upright Fill/Repeat/Model-UV projection, MaxRects PBR "
          "atlas export (16-bit Normal/Height + ORM + atlas.json) & consolidated mesh baking preserving untouched "
          "materials/bones, AI Clean missing-provider prompt, and staged PREVIEW/APPLY verification",
          marker="ANGELO_V400_PHOTO_PEEL_E2E_OK", timeout=180,
          notes="No provider, account or network."),
    Suite("test_blender_v400_puppet_25d_e2e.py", BACKGROUND,
          "v4.0.0 2.5D Layered Puppet, Hybrid Head & Full-360° 2D-Look 3D Camera Cheat Studio E2E: preset & PSD "
          "round-trip, curved Z-stratified cutout cards with sclera-alpha iris clipping, Armature + spring hair sway "
          "bake, non-stretching 2.5D-head-on-3D-body attach, C Simple Expression 360° view-cheat verification with "
          "zero dependency cycles, glTF 2.0 GLB export, Unity/Godot/Three.js/Unreal scripts, and EEVEE proof renders",
          marker="ANGELO_PUPPET_25D_E2E_OK", timeout=240,
          notes="No provider, account or network."),
    Suite("test_blender_v400_rig_anim_studio_e2e.py", BACKGROUND,
          "v4.0.0 Modular Procedural Rig, Reference Layers, Layered Bone/Curve Skinning, Direct Surface Posing, "
          "Per-Shot Sculpt & Sticky Pin, Delta Mush/RBF/Voronoi, Live Pre-Subsurf AGCD Cage Streaming, Zero-Mutation "
          "Playback Cache & Multi-Shot Editorial Sequence E2E",
          marker="ANGELO_RIG_ANIM_STUDIO_E2E_OK", timeout=240,
          notes="No provider, account or network."),
    Suite("test_blender_v400_gsplat_rig_e2e.py", BACKGROUND,
          "v4.0.0 Animated Mesh-to-3DGS & Triangle-Bound Splat Studio E2E: UV-textured adaptive Sobel/curvature/"
          "silhouette sampling, compiled C++ Geometry Nodes ANGELO_GSPLAT_RIG exact parity (<1e-4) under 135° sharp "
          "elbow Armature + Shape Key deformation, stretch clamping, captured 3DGS binding with live Wigner-D L1 SH "
          "rotation, density heatmap round-trip, detail-preserving optimizer, 4DGS SPZ v2 & PLY bake/read-back, "
          "unbind/remove cleanup, and upgraded angelo.mesh_to_gsplat operator",
          Report("gsplat-rig-e2e.json"), marker="ANGELO_GSPLAT_RIG_E2E_OK", timeout=240,
          notes="No provider, account or network."),
    Suite("test_blender_v400_decals_weathering_e2e.py", BACKGROUND,
          "Live Blender 5.3 E2E for Conform curved decals (200-deg pipe wrap, corrugated wall, rigged arm deformation "
          "& bake) and weathering_ops (EEVEE/Cycles-identical GN masks, shared-material lossless Principled splice & "
          "SHA-256 fingerprint restore, dependency cycle refusal & FREEZE, thin-shell decay & WT_TOPOLOGY_LOCKED guard, "
          "SCATTER_AROUND, masked GROW_AROUND ivy, 4-channel mask-atlas BAKE, shader_translate bake_needed & RECIPE)",
          Report("decals-weathering-e2e.json"), marker="ANGELO_DECALS_WEATHERING_E2E_OK", timeout=240,
          notes="No provider, account or network."),
    Suite("test_blender_v400_pbr_brush_e2e.py", BACKGROUND,
          "v4.0.0 Native Painterly PBR Brush Engine & .abr Importer E2E: Photoshop .abr v6.2 import + optional "
          "Blender Texture Paint/Sculpt Brush Asset sync without mutating active brush, staged PREVIEW/APPLY "
          "painterly 3D stroke with Dual Brush, Wet Edges, Color/PBR Dynamics, streak-free local-X Mirror, "
          "real Undo stale-cache invalidation, card preset persistence, and UDIM 1002 multi-tile preservation",
          Report("pbr-brush-e2e.json"), marker="ANGELO_PBR_BRUSH_E2E_OK", timeout=180,
          notes="No provider, account or network."),
    Suite("test_blender_v400_motion_pivot_ref_e2e.py", BACKGROUND,
          "v4.0.0 Live Multi-Pivot, Offset-Layer Anti-Pop & Motion Video Reference Deck E2E: off-origin TEMP_PIVOT "
          "falloff, cycle-free live multi-pivot session & staged MULTI_PIVOT_APPLY/INSPECT (BASE & OFFSET_LAYER), "
          "anim_leg_antipop OFFSET_LAYER/KEYFRAMES_ONLY/CURRENT_FRAME + stack/ownership guards, and "
          "motion_ref_deck_ops security sniffer, annotations, CONTACT_SHEET, EXPORT_FRAMES & rollback",
          marker="ANGELO_MOTION_PIVOT_REF_E2E_OK", timeout=240,
          notes="No provider, account or network."),
    Suite("test_blender_v410_animator_handkey_e2e.py", BACKGROUND,
          "v4.1.0 Hand-Keying Animator Pack E2E: cycle-free Simple-Expression Live Soft-IK (scale invariance, "
          "FK->IK snap & straight-limb asymptote bypass, staged commit/rollback, empty-scope refusal), Limb Anti-Pop "
          "v2 (ARMS/ALL, mid-clip IK<->FK auto-segmentation preserving BLEND & FK channels, animated Soft-IK "
          "double-compression guard, HUD scope/IK), Pose-Mode Pivot Bank (MESH_SOLE chirality on rotated rig, "
          "zero-mode-switch rotate <0.1mm slip, SPARSE_FIT in BASE & OFFSET_LAYER), and Ref Deck grayscale/plumb/TEXT",
          marker="ANGELO_ANIMATOR_V410_HANDKEY_E2E_OK", timeout=240,
          notes="No provider, account or network."),
    Suite("test_blender_v400_cornea_eye_e2e.py", BACKGROUND,
          "v4.0.0 Real-Time Cornea & Eye Studio E2E: parametric eyeball pair analytic normals & non-overlapping UVs, "
          "flattened EEVEE/Cycles node-graph lighting-rule validation, synthetic GNM dual-shell UPGRADE & RESTORE, "
          "linked-data refusal, Cycles Bake-View fallback baking, MIT runtime shader bundle SHA-256 verification, "
          "EEVEE LightAccumulation radiance calibration, caustic crescent, retro-reflection eyeshine, grazing NaN-free "
          "EXR check, and Character Studio eyes tab integration",
          marker="ANGELO_CORNEA_EYE_E2E_OK", timeout=240, needs_opengl=True,
          notes="No provider, account or network."),
    Suite("test_blender_v400_twist_corrective_e2e.py", BACKGROUND,
          "v4.0.0 Limb Twist Ramp & Game-Ready Corrective Bones Studio E2E: UE5 sibling twist chains (N=3), "
          "gimbal-free SWING_TWIST_Y & misaligned-hand projected quaternion C Simple Expression drivers, LBS "
          "ring uniformity/linearity/radius validation (Preserve Volume OFF), FULL_BODY BVH-placed anatomical "
          "corrective bones with donor-only geodesic carving, Action bake fidelity, exact REMOVE round-trip, "
          "Rigify rig_auto_twist_ramp SEAM smoothing, and staged PREVIEW->APPLY commit isolation",
          Report("twist-corrective-e2e.json"), marker="ANGELO_TWIST_CORRECTIVE_E2E_OK", timeout=240,
          notes="No provider, account or network."),
    Suite("test_blender_v400_import_versioning.py", BACKGROUND,
          "v4.0.0 Import Fidelity, PMX Welding & Side-by-Side Versioning E2E: glTF merge_vertices + no stray bone "
          "icosphere, PMX expression weld keeping UVs/split normals, sandboxed asset_import PMX, name_prefix/offset/"
          "angelo_source_id, shared-texture glTF coexistence, and visual_3d_diff cross-version matching",
          Report("v400-import-versioning.json"), timeout=240,
          notes="No provider, account or network."),
    Suite("test_blender_v400_garment_tailoring.py", BACKGROUND,
          "v4.0.0 Garment Tailoring, Honest Seams & Kimono Under-Sleeve E2E: open-seam honesty, button exclusion, "
          "UI warnings, interlining paint composition, Studio blazer lapels, real darts, XS-XL grading, sleeve "
          "anti-crumple fixes, kimono block, close-fitting juban under-sleeve, and arm-raise correctives",
          Report("v400-garment-tailoring.json"), marker="ANGELO_V400_GARMENT_TAILORING_TEST_OK", timeout=240,
          notes="No provider, account or network."),
    Suite("test_blender_v400_cloth_visibility.py", BACKGROUND,
          "v4.0.0 Full-ROM Clothing Check & 8-Camera Skin Visibility E2E: 15-pose FULL battery incl. arms_down, "
          "per-pose clipping receipts, poke-through vs open-gap detection, and under-sleeve gap elimination",
          Report("v400-cloth-visibility.json"), marker="ANGELO_V400_CLOTH_VISIBILITY_TEST_OK", timeout=240,
          notes="No provider, account or network."),
    Suite("test_blender_v400_phone_pipeline.py", BACKGROUND,
          "v4.0.0 Full-to-Phone Model Pipeline E2E: expression-welded LODs with painted-line protection, all UVs/"
          "color attributes/outline shells preserved, cloth-sim-to-bones Procrustes bake, and angelo.full_to_phone_model",
          marker="ANGELO_V400_PHONE_PIPELINE_TEST_OK", timeout=240,
          notes="No provider, account or network."),
    Suite("test_blender_v400_ref_ue_preview.py", BACKGROUND,
          "v4.0.0 Reference Camera Solve & UE 5.9 Preview E2E: landmark camera solve with roll, inner-line scoring, "
          "SCENE_CAMERA compare, UE 5.9 posed/morph glTF export, live hash invalidation, and UNREAL_DIRECT tone mapping",
          Report("v400-ref-ue-preview.json"), marker="ANGELO_V400_REF_UE_PREVIEW_TEST_OK", timeout=240,
          notes="No provider, account or network."),
    Suite("test_blender_v400_hair_dynamics.py", BACKGROUND,
          "v4.0.0 Strand Hair Dynamics & Deforming-Mesh Collision E2E: Blender 5.3 XPBD Cosserat-rod hair physics on "
          "skinned head (12 cm + 90 deg rotation, <1 mm root drift) + 5-digit rigged hand capsule collision with "
          "negative controls, child-strand ordering/non-swimming/pushout, presets/wind/UV repair/conversions/refusals, "
          "SimCache .blob bake + staleness, UE5 .abc guard, journaled rollback, action_budget/catalog_graphs, and PREVIEW/APPLY/Undo",
          marker="ANGELO_HAIR_DYNAMICS_V400_TEST_OK", timeout=300,
          notes="No provider, account or network."),
    Suite("test_blender_v400_painterly_foliage_e2e.py", BACKGROUND,
          "v4.0.0 Painterly Foliage & Stylized Canopy Studio E2E: multi-lobe stylized tree generation (6 presets), "
          "smooth canopy normal transfer (<=1 deg med / <=4 deg p99) via live ANGELO_PAINTERLY_FOLIAGE GN modifier, "
          "REALIZED and INSTANCED rigid-rotation invariance, DRESS_PROXY, RESTYLE_MESH, partial SET_PARAMS, "
          "BAKE_GAME_READY LOD0-LOD3 + glTF 2.0 alphaMode=MASK round-trip, EEVEE NPR & Cycles Toon visual parity "
          "with transparent-bounce auto-sizing, INSPECT diagnostics, and REMOVE cleanup",
          Report("painterly-foliage-e2e.json"), marker="ANGELO_PAINTERLY_FOLIAGE_E2E_OK", timeout=240,
          notes="No provider, account or network."),
    Suite("test_blender_v400_body_jiggle_e2e.py", BACKGROUND,
          "v4.0.0 Body Jiggle Studio E2E: anatomical breast & glute region detection, compiled Geometry Nodes Mesh "
          "mode (zero rig edits, 180° rotation parity, garment lockstep, Flesh modifier coexistence & stack order), "
          "Bone mode (zero-drift anchor weight stealing, Blender 5.3 Action.layers OFFSET layer + Base anchors, "
          "Rigify reuse, NLA coexistence), interactive region overrides, non-destructive TEST_BOUNCE, double-apply-"
          "guarded VRM 1.0/VRChat/Godot/Unreal exports, exact REMOVE weight restoration, and PREVIEW isolation",
          Report("body-jiggle-e2e.json"), marker="ANGELO_BODY_JIGGLE_E2E_OK", timeout=240,
          notes="No provider, account or network."),
    Suite("test_blender_v400_mocap_e2e.py", BACKGROUND,
          "v4.0.0 Cross-Platform Multi-Person MoCap Studio & GNM Body v4.0 E2E: live stage protocols & raw .amcap "
          "replay, MoCap Doctor cleanup, multi-surface BVH contact pinning, Hof XCoM balance, seamless locomotion "
          "loops, C3D optical solver, self-calibrating multi-camera multi-person TTO triangulation, VCam focus bake, "
          "GNM Body 37K + 64/28 twist drivers + OpenXR-68/XR_ANDROID tongue + UPDATE_BODY action preservation, and "
          "monocular video-to-VRM retarget with single-standard face_router & deterministic VRM SpringBone bake",
          marker="MOCAP_E2E_ALL_PASSED", timeout=240,
          notes="No provider, account or network."),
    Suite("test_blender_decal_wrap.py", BACKGROUND,
          "Live Blender 5.3 E2E for v4.0.0 Conform Decals upgrades: double-sided curved shells, Procrustes sphere "
          "relaxation, smooth placement normals & overhang guard, deformation-safe Facing Fade & Cycles bake "
          "attenuation, on-demand |controls Roughness & Normal Strength (Alt+D isolation & keyframed animation), "
          "synchronous decal_edit/decal_inspect/decal_switch_conform, scripted set-then-bake flush, and WYSIWYG "
          "hover preview cache",
          Report("decal-wrap.json"), marker="ANGELO_DECAL_WRAP_V400_OK", timeout=240,
          notes="No provider, account, network or GPU (Cycles on the CPU)."),
    Suite("test_blender_v400_blend_compact_e2e.py", BACKGROUND,
          "v4.0.0 Compact .blend & .angelo Scene / Bundle Codec E2E: ANALYZE breakdown, stock-Blender-compatible "
          "COMPACT_BLEND (ZSTD_SEEKABLE, LOSSLESS, PERCEPTUAL with ORM pack + WebP + EXR-DWAA + BitRound + F-curve "
          "decimation), non-destructive copy save, single-file ANGELO01 & multi-file ANGBDL01 concurrent bundle "
          "encode/verify/decode SHA-256 bit-exact round-trip, zero-Blender angelo_convert.py CLI, and live open "
          "verification in Blender 5.3",
          Report("blend-compact-e2e.json"), marker="ANGELO_BLEND_COMPACT_E2E_OK", timeout=240,
          notes="No provider, account or network."),
    Suite("test_blender_v400_cad_subd_stability_e2e.py", BACKGROUND,
          "v4.0.0 CAD/BIM/Revit Remodeling+3-Way Sync, Low-LoD SubD Control Cages & Heavy-Scene Stability E2E: "
          "IFC Rev 1->Rev 2 override-preserving sync (UNCHANGED/MOVED_ONLY/GEOMETRY_CHANGED/ADDED/DELETED), "
          "DXF BLOCK/INSERT assembly, reverse-SubD & C++ quad retopology cages, holding loops/crease/bevel weights, "
          "LIGHT_AUDIT/STABILIZE_SCENE/RESTORE, Light Mixer 16-group cap & C++ modifier/GN explosion guards",
          Report("cad-subd-stability-e2e.json"), marker="ANGELO_CAD_SUBD_STABILITY_E2E_OK", timeout=240,
          variants=(
              Variant("guard_50k", (("ANGELO_MODIFIER_GUARD_MAX_VERTS", "50000"),),
                      "Runs full CAD/SubD/Stability E2E with active 50K C++ modifier/GN explosion guard"),
          ),
          notes="No provider, account or network."),
    Suite("test_blender_v400_vfx_shot_e2e.py", BACKGROUND,
          "v4.0.0 VFX Shot Studio E2E: staged angelo_scene_program APPLY & mixed mutate+read, OCIO/ACES 1.3 & 2.0 "
          "exact match & Log IDTs, Macbeth 3x3 & .cube LUT, per-camera overscan + paired 32-bit STMap EXRs + VFX "
          "camera exchange, LookDev rig + turntable wedge + clipped-HDRI unclipper, live Cycles Shadow Catcher Pro "
          "pixel check + 0 orphan compositor nodes, View Layers/AOVs/Nuke .nk/Fusion .comp/Blender rebuild, real "
          "Cycles 2.5D projection bake, clean plate, 3DGS proxy, OTIO/EDL, HTML dailies & unsaved-scene export",
          marker="ANGELO_V400_VFX_SHOT_E2E_OK", timeout=240,
          notes="Cycles CPU on tiny 64x64 test scene; no provider, account or network."),
    Suite("test_blender_v400_crowd_studio_e2e.py", BACKGROUND,
          "v4.0.0 Procedural Crowd Studio E2E: clean-room IK-locked built-in pose bank (<1cm foot slide), compiled C++ "
          "Geometry Nodes Angelo_Crowd_System live verification + save/reload survival, AUDIENCE/CIRCLE/FOLLOW_CURVE/"
          "SIDEWALK (roads_facades bridge)/MARCH/STADIUM/SURFACE/WEIGHT_PAINT/GROUPS formations, GPU/CPU RVO2 navmesh "
          "collision avoidance with height-band obstacles and steep cliff refusal, Cycles shutter motion blur safety, "
          "count-invariant palettes/teams, per-instance overrides, custom rigged actor baking with Blender 5.3 Action "
          "Slots, selective REALIZE with Instancer color preservation, and atomic glTF+VAT+CSV+tracks.bin+MIT shader export",
          Report("crowd-studio-e2e.json"), marker="ANGELO_CROWD_STUDIO_E2E_OK", timeout=240,
          notes="No provider, account or network."),
    Suite("test_blender_v400_painterly_e2e.py", BACKGROUND,
          "v4.0.0 3D Painterly Brushstroke Studio E2E: Rest-Bound Stroke Shell multi-pass ribbons, camera-only "
          "visibility & binary DITHERED bristle atlas, exact EEVEE 5.3 <-> Cycles parity at noon & sunset, C Simple "
          "Expression ToD drivers, opaque caustic painterly water, terminal Paper & Dry-Brush compositor coexistence "
          "with lookdev_turntable, rigged Shape Key + Subsurf rebind fallback, broken-clay guards, GLB/UV export & restore",
          Report("painterly-e2e.json"), marker="ANGELO_PAINTERLY_E2E_OK", timeout=240,
          notes="No provider, account or network."),
    Suite("test_blender_v410_sewing_gather_folds.py", BACKGROUND,
          "v4.1.0 Sewing-Driven Gather Folds E2E: garment_procedural_shell SEW_GATHER_FOLDS (SKIRT_GATHER, BRIDGE_RIMS, "
          "SURFACE_TUCKS), LiveDrapeSession loose-edge sewing extraction & progressive ramping, deformable_physics_sim "
          "ramp_seams & remove_loose_edges, and garment_pattern_graph planned_ba_ratio with gather-safe welding",
          Report("sewing-gather-folds.json"), marker="SEWING_GATHER_FOLDS_E2E_OK", timeout=240,
          notes="No provider, account or network."),
    Suite("test_blender_v410_flex_folds.py", BACKGROUND,
          "v4.1.0 Dynamic Flex Folds E2E: flex_folds_ops QUICK_SETUP, post-armature GN anisotropic strain & pure-C "
          "Simple Expression drivers, CONFIGURE (DARKEN/MULTIPLY/REPLACE on black + sheer stockings), 3D zone gizmos, "
          "STAMP_DRAWN_CREASES, RESTING_WRINKLES AUTO_FIND/patch, safe PREVIEW_BEND SET/RESET, MIT EXPORT_RUNTIME "
          "(VRChat/Unity/UE5/Godot/Three.js/Quest PNGs), and verbatim REMOVE material restoration",
          Report("flex-folds.json", "ok"), marker="FLEX_FOLDS_E2E_OK", timeout=240,
          notes="No provider, account or network."),
    Suite("test_blender_v410_cine_camera.py", BACKGROUND,
          "v4.1.0 Weighted Cinematic Camera Studio E2E: cine_camera_ops 18 physical supports (incl. LOW_STABILIZER, "
          "TRINITY, ARM_CAR + kerb lift), shot-size framing (ECU..WIDE/OTS), 120 Hz spring/gait/FPV solver, mid-shot "
          "pass handoffs, lagged TRAIL/FOLLOW, overshooting whip pans, diopter focus pulls, log-focal zooms, 96 Hz BVH "
          "collision/pan-stutter/framing/CoC AUDIT_CAMERA, verified bisection AUTO_FIX, 7 Cinema Lens Kits + Camera "
          "Look focus breathing, footstep markers, rig proxies, Storyboard batch & cut continuity audit, BAKE_SHOT & "
          "lossless REMOVE_SHOT",
          Report("cine-camera.json"), marker="CINE_CAMERA_E2E_OK", timeout=240,
          notes="No provider, account or network."),
    Suite("test_blender_v410_procedural_traversal.py", BACKGROUND,
          "v4.1.0 Goal-Directed Procedural Traversal, Scene-BVH Stair Foot Placement & Ballistic Jump E2E: "
          "proc_motion_ops COMPOSE_TRAVERSAL (arrive -> level_blockout stairs -> ballistic jump) with real Blender "
          "BVHTree terrain queries, object/marker waypoint resolution, dry_run Traversal Critic, multi-elevation "
          "retarget_feet planting (zero Z=0 crushing), Angelo_Step_* timeline markers & arrival GENERATE_GAIT",
          Report("procedural-traversal.json"), marker="ANGELO_PROC_TRAVERSAL_E2E_OK", timeout=240,
          notes="No provider, account or network."),
    Suite("test_blender_v410_camera_flatten.py", BACKGROUND,
          "v4.1.0 Dynamic 360° Camera-Axis Perspective Flattening E2E: puppet_25d_ops SETUP_CAMERA_FLATTEN / "
          "TOGGLE_CAMERA_FLATTEN compiled Blender 5.3 Geometry Nodes Angelo_CameraFlatten_GN, live Active Camera "
          "360° orbit + Auto-FOV telephoto equivalence + ortho/telephoto/null-camera auto-bypass, multi-mesh Head+Hair+"
          "Eyes lockstep with Head-bone collar exclusion, 0.0-drift CORNER normal preservation over AngeloAnimeFaceNormals "
          "& Solidify outlines, TO_CAMERA radial mode, WHOLE body mode, coexistence with SETUP_3D_VIEW_CHEAT, MIT "
          "Unity/UE5/Godot/Three.js shader export, EEVEE Next Before/After render proof & scoped REMOVE cleanup",
          Report("camera-flatten.json", "ok"), marker="ANGELO_CAMERA_FLATTEN_E2E_OK", timeout=240,
          notes="No provider, account or network."),
    Suite("test_blender_v410_node_auto_layout.py", BACKGROUND,
          "v4.1.0 Default Left-to-Right Non-Overlapping Node Editor Auto-Layout E2E: default auto_arrange_nodes=True "
          "preference, node_graph_patch (MATERIAL, GEOMETRY with Repeat zone, COMPOSITOR, WORLD), material_pbr_setup "
          "with socket-ordered PBR textures, material_pbr_preset triplanar brick, ScriptPass for angelo_execute_python, "
          "artist NodeFrame preservation, angelo.node_graph_arrange & angelo.node_graph_coauthor_tidy operators + Undo",
          Report("node-auto-layout.json"), marker="ANGELO_NODE_AUTO_LAYOUT_E2E_OK", timeout=180,
          notes="No provider, account or network."),
    Suite("test_blender_v410_ipc_physics.py", BACKGROUND,
          "v4.1.0 Exact IPC Cloth, Volumetric Finite-Cell Soft Bodies, Ideal-Gas Inflatables, Drop-In Modifier Baking "
          "& Cosserat Hair E2E: read-only INSPECT_IPC, zero-self-intersection IPC cloth drape, open-hole Finite-Cell "
          "GUMMY_BEAR volumetric soft body, AUTO-routed closed-shell PILLOW_PLUMP inflatable, live angelo.ipc_bake_modifier "
          ".bphys point-cache bake for Blender Cloth & Soft Body modifiers + staged SHAPE_KEYS fallback, two-way "
          "multiphysics_coupled_sim(IPC_EXACT), and hair_dynamics_sim(BAKE_COSSERAT) Cosserat rod hair",
          Report("ipc-physics.json"), marker="ANGELO_IPC_PHYSICS_E2E_OK", timeout=240,
          notes="No provider, account or network."),
    Suite("test_blender_v410_jolt_physics.py", BACKGROUND,
          "v4.1.0 Jolt 5.6.0 Multi-Threaded Rigid Bodies & Bonded Structural Destruction E2E: live SYSTEM_READINESS "
          "& scene_settings telemetry, read-only INSPECT_JOLT, drop-in RigidBodyWorld .bphys POINT_CACHE bake with "
          "auto-decomposed concave dynamic MESH + native Blender timeline playback, Free/Restore cache, KEYFRAMES "
          "bake + Reset Rest, Jolt-backed material_fracture_sim bonded destruction, and staged multiphysics_coupled_sim(JOLT)",
          Report("jolt-physics.json", "ok"), marker="ANGELO_JOLT_PHYSICS_E2E_OK", timeout=180,
          notes="No provider, account or network."),
    Suite("test_blender_v410_interactive_lessons_and_hair_panels.py", BACKGROUND,
          "v4.1.0 Offline Interactive Guided Lessons, Studio Card Control Spotlighting & Stylized Hair Artist "
          "Ergonomics E2E: 6 built-in starter-scene lessons in Learn, Watch/Takeover/< Back rollback, "
          "angelo_coach_guide LIST_LESSONS & highlight_control, stylized_hair_panel SKETCH_PLAN, SHAPE_POINTS, "
          "PAINT_STRAND (stroke + outline flood-fill + X-mirror + Trunk/Branch hierarchy), ERASE_STRAND, "
          "COMPILE_LOCKS (Strip UV + spec writeback + strand gizmo), MIGRATE_SUBASSEMBLY (procedural + .blend "
          "auto-refit), HEAD_PROXY patch overlap, and read-only INSPECT",
          Report("interactive-lessons-hair-panels.json"), marker="ANGELO_V410_INTERACTIVE_LESSONS_HAIR_PANELS_OK",
          timeout=240, notes="No provider, account or network."),
    Suite("test_blender_v410_face_smooth.py", BACKGROUND,
          "v4.1.0 Adaptive Zero-Phase Facial Temporal Smoothing & GNM Capture Stabilization E2E: "
          "gnm_head_studio STABILIZE_FACE (raw Action preservation + blink-peak exactness + saccade-safe eye bones) "
          "& VIDEO_FACE_CAPTURE (frames_weights + external GNM OpenXR params_npz_path), mocap_studio_ops CLEAN "
          "(CHECK face telemetry, standalone FACE_ADAPTIVE, and combined body+face FIX), angelo.face_capture "
          "Adaptive (Blink-Safe) CSV import, and .blend save round-trip",
          Report("face-smooth.json"), marker="ANGELO_FACE_SMOOTH_E2E_OK",
          timeout=180, notes="No provider, account or network."),
    Suite("test_blender_v410_apic_fluid.py", BACKGROUND,
          "v4.1.0 Sparse 8x8x8-Tiled GPU APIC Liquids, 3-Part Surface Bubbles & GPU BFECC Steam E2E: "
          "read-only INSPECT_APIC, live Metal/CPU APIC espresso pour into lathe vessel + animated .usdc "
          "MeshSequenceCache + GN Angelo_PoolSmooth + Crema SSS/Voronoi material, chained fluid_whitewater_sim "
          "SURFACE_BUBBLES animated .usdc with dual Fresnel shader, chained fluid_vdb_sequence BFECC steam "
          "coupled to rising liquid + fast Cycles volume shading, SimCacheStore .usdc/.vdb inspection, and "
          "legacy PBF backward compatibility",
          Report("apic-fluid.json"), marker="ANGELO_APIC_FLUID_E2E_OK", timeout=240,
          notes="No provider, account or network."),
    Suite("test_blender_v410_gnm_portrait_head.py", BACKGROUND,
          "v4.1.0 GNM Portrait PBR Bake, 31-mm Anatomical Sliders & Anchored 3D Facial Hair E2E: "
          "multi-photo PHOTO_TO_HEAD + neutralize_expression + automatic 4-map UDIM 1001 PBR skin bake "
          "(BaseColor/Normal/Roughness/glTF AO), read-only LIST_SLIDERS & INSPECT_HEAD, standalone "
          "barycentric-anchored 3D GROOM_FACIAL_HAIR (CURVES & MESH_STRANDS), millimeter EDIT_SLIDERS_MM "
          "with L/R asymmetry, coupled keep_sliders decoupling & 0.00 mm hair lock, exact HISTORY_REVERT, "
          "GLB export round-trip, and Character Studio card live actions",
          Report("gnm-portrait-head.json", "ok"), marker="ANGELO_GNM_PORTRAIT_HEAD_E2E_OK", timeout=180,
          notes="No provider, account or network."),
    Suite("test_blender_v410_anisotropic_scratches.py", BACKGROUND,
          "v4.1.0 Anisotropic Micro-Scratches E2E: native C++/BSL/SVM/OSL ShaderNodeTexAngeloScratches, "
          "Cycles directional specular highlight orientation check (0 vs 90 deg), shared-material multi-object "
          "isolation & exact SHA-256 fingerprint restoration on independent REMOVE(effect='SCRATCHES'), honest "
          "Coat refusal vs explicit ALLOW_APPROXIMATION, double-angle EXR preconversion, and EEVEE honesty badges",
          marker="ANGELO_ANISOTROPIC_SCRATCHES_E2E_OK", timeout=180,
          notes="No provider, account or network."),
    Suite("test_blender_v410_yarn_tailoring.py", BACKGROUND,
          "v4.1.0 Folded Pleats, Render-Time 3D Yarn Weave & Cloth Sweep E2E: crossing-free 9-pleat KNIFE "
          "flat-strip skirt drafting, Exact IPC localized crease fold_memory vs no-memory retention proof, "
          "Blender 5.3 GeometryNodeSampleUVSurface 3D yarn weave live cloth-follow depsgraph verification, "
          "read-only YARN_WEAVE_INSPECT, lossless removal, and 2x2 stiffness x fold_memory sweep 3D grid + apply/clear",
          Report("yarn-tailoring.json"), marker="ANGELO_YARN_TAILORING_E2E_OK", timeout=300,
          notes="No provider, account or network."),
    Suite("test_blender_v410_toumeikan_anime.py", BACKGROUND,
          "v4.1.0 Translucent Anime Film ('Toumeikan'), Through-Bangs & Bone-Radial GN E2E: puppet_25d_ops "
          "SETUP_THROUGH_BANGS / TOGGLE_THROUGH_BANGS compiled Blender 5.3 Angelo_ThroughBangs_GN with 0.0 px "
          "camera-ray alignment, profile fade, CameraFlatten coexistence & MIT shader export; anime_face_normals "
          "BONE_RADIAL Angelo_BoneRadialNormals_GN posed Head rotation tracking & angelo_smooth_normal storage; "
          "AngeloNPRStylized v2 ridge-safe rim & backlit wrap; TOUMEIKAN cel look, TOUMEIKAN_POM parallax hair "
          "luster + skin bleed, 3-elevation RGB Face SDF & live EEVEE Next + Cycles renders",
          Report("toumeikan-anime.json", "ok"), marker="ANGELO_TOUMEIKAN_ANIME_E2E_OK", timeout=240, needs_opengl=True,
          notes="No provider, account or network."),
    Suite("test_blender_v410_parametric_character.py", BACKGROUND,
          "v4.1.0 Coupled Parametric Character Recipe, Art-Traced Face Curves, Multi-Tier Skirts, Costume Trims & "
          "Radial Secondary Spring-Bone Chains E2E: anime_eye_kit IDOL_STAR face curves + STAR pupils with Darboux "
          "anchoring, char_measure millimeter cross-sections + cross_section_table_mm fit, 4-tier crossing-free "
          "IDOL_4_TIER pleated skirt + Darboux-anchored trims (0.00 mm drift across coupled body_fat/skirt/hair/rig "
          "cascade & non-compounding _Angelo_ParamBase reset), radial 8x4 secondary spring-bone chains + thigh "
          "colliders + VRM/VRChat/Godot/UE5 descriptors, PREVIEW non-mutation, and direct undoable operators",
          Report("parametric-character.json", "ok"), marker="ANGELO_PARAMETRIC_CHARACTER_E2E_OK", timeout=240,
          notes="No provider, account or network."),
    Suite("test_blender_weight_transfer.py", BACKGROUND,
          "v4.1.0 Robust Skin Weight Transfer via Harmonic Weight Inpainting E2E: double-walled open sleeveless vest "
          "(outer shell + inward-facing inner lining + open lapels + detached fur collar) + turtleneck over rigged "
          "humanoid body, NATIVE_EIGEN_LDLT exact 1-to-1 hard lining ties, zero geometry/shape-key mutation, posed "
          "double-wall thickness preservation, tight I-pose armpit anatomy isolation, Transfer/Inpaint masks, locked & "
          "garment-only deform bone preservation, Weight Paint mode, multi-target atomic rollback, 1-step Undo, and "
          "staged skin_weight_layer(TRANSFER) + cloth_refit_avatar/multilayer(ROBUST_INPAINT)",
          Report("weight-transfer.json", "ok"), marker="ANGELO_WEIGHT_TRANSFER_E2E_OK", timeout=180,
          notes="No provider, account or network."),
    Suite("test_blender_v410_pose_gallery.py", BACKGROUND,
          "v4.1.0 3D Pose Gallery (84 Starter Poses + Duo), Runtime Collision & ROM Guards, Control Ref Pack & "
          "Photo-to-Pose E2E: full-body sculpted CC0 studio mannequin + CORRECTIVE_SMOOTH + auto Angelo_PoseROM "
          "LIMIT_ROTATION/IK constraints, pose_library_ops SEARCH_BANK/APPLY_BANK/INSPECT_POSE/SET_LIMITS, "
          "live backward-knee/owl-neck stop & artist-constraint preservation, 72-pose zero gimbal drift & mesh "
          "clearance sweep, bulky +8.5 cm armor & 50% mid-blend collision push-out, bulky +9 cm Duo separation, "
          "MULTI_ANGLE_PACK Clay/LineArt/high-contrast Depth export, and corrupted noisy PHOTO_TO_POSE auto-repair",
          Report("pose-gallery.json", "ok"), marker="ANGELO_POSE_GALLERY_E2E_OK", timeout=180,
          notes="No provider, account or network."),
    Suite("test_blender_v410_hair_guide_cage.py", BACKGROUND,
          "v4.1.0 Coupled 6-Group Hair Guide Cage & Overlap-Order Solver E2E: read-only GUIDE_CAGE_INSPECT, "
          "6 anatomical groups (37 color-coded 3D guide curves + all-quad Stylized Hair locks + Hair Card glTF), "
          "bounded mm/% parameter coupling, 0-violation curve overlap-order solver, group visibility toggle, "
          "baseline ghost overlay, Salon half-up bun + Zone Dye composition, Entry #6 lock patch, direct operators, "
          "and 2x2 Front/Right/Back/Top orthographic 4-view sheets",
          Report("hair-guide-cage.json", "ok"), marker="ANGELO_HAIR_GUIDE_CAGE_E2E_OK", timeout=180,
          notes="No provider, account or network."),
    Suite("test_blender_v410_tailor_airflow_ipc.py", BACKGROUND,
          "v4.1.0 Two-Way Coupled Airflow, Tailor Mode Craft & Multi-Pass Adaptive IPC E2E: live Metal/CPU staggered-MAC "
          "coupled airflow + CONE/MESH nozzles + Exact IPC cloth & Cosserat hair + AGAF cache + BAKE_FLOW_VIEW streamlines "
          "& slice heatmaps + declarative recipe evaluation; Tailor SUGGEST_SEAMS ease bands + multi-ply seam allowances "
          "& explicit 0 deg fold + START_FROM_FRAME immutable flat-rest / BACK_TO_FIRST_START 0.000 mm restore + "
          "CHECK_FIT_SLIDE + HOLD_WAIST + TOPSTITCH_ADD + TRIM_TACK_ADD + Blender 5.3 GeometryNodeMergePoints "
          "FINISHED_VIEW_BUILD (authorized closed seams welded, unsewn panels separate) & lossless REMOVE; and "
          "conforming red-green Multi-Pass Adaptive IPC Refinement (passes=2, 0 T-junctions) + exact RESTORE_COARSE_MESH",
          Report("tailor-airflow-ipc.json", "ok", env="ANGELO_E2E_REPORT"), marker="ANGELO_TAILOR_AIRFLOW_IPC_E2E_OK", timeout=240,
          notes="No provider, account or network."),
    Suite("test_blender_v410_anyhair_groom.py", BACKGROUND,
          "v4.1.0 Native C++20 Volumetric Mesh-to-Hair, Sculpted Beard Groom, Hair Cards v2 (VRoid ANIME_BLADES & "
          "MetaHuman REALISTIC_LAYERS), Realistic Curves-to-Anime-Blades, Prefab Quad Scalp, 5 um Cubic UE5 .abc & "
          "Maya XGen E2E: real Blender 5.3 CURVES bound to UV scalp + Angelo Hair Dynamics attach compatibility, "
          "verified glTF 2.0 export, staged commit/rollback cleanliness, and live anyhair_volumetric readiness",
          Report("anyhair-groom.json", "ok", env="ANGELO_E2E_REPORT"), marker="ANGELO_ANYHAIR_GROOM_E2E_OK", timeout=240,
          notes="No provider, account or network."),
    Suite("test_blender_v410_view_diagnostics.py", BACKGROUND,
          "v4.1.0 Native Visual Diagnostics on angelo_view E2E: 4-angle turnaround contact sheets with 45-deg axes, "
          "pure B&W SILHOUETTE shading + metrics, read-only target isolate preserving lights/selection/active/dirty=False "
          "and refusing excluded Edit Mode, before/after against STRIP/HEATMAP/sheet-to-sheet diff with camera_matched "
          "& ranked hotspots, auto-hotspot defect magnification (crop=HOTSPOT), and reference compare=HEATMAP",
          Report("view-diagnostics.json", "ok"), marker="ANGELO_VIEW_DIAGNOSTICS_E2E_OK", timeout=180,
          needs_opengl=True, notes="No provider, account or network."),
)
# The suites on production_jobs_harness, which discounts Cycles' kernel loads (test_native_kernel_load keeps it whole).
KERNEL_LOAD_CAPPED = ("test_blender_disk_simulation.py", "test_blender_fluid_jobs.py", "test_blender_fluid_varied.py",
                      "test_blender_job_desktop.py", "test_blender_mantaflow.py", "test_blender_production_bakes.py",
                      "test_blender_production_renders.py", "test_blender_render_child.py",
                      "test_blender_render_deadline.py", "test_blender_render_deliverables.py",
                      "test_blender_render_kernels.py", "test_blender_render_samples.py", "test_blender_shot_video.py", "test_blender_udim_bakes.py")
SUITES = tuple(replace(suite, kernel_load_cap=KERNEL_LOAD_CAP_S) if suite.script in KERNEL_LOAD_CAPPED else suite
               for suite in SUITES)



def by_name():
    return {suite.name: suite for suite in SUITES}
