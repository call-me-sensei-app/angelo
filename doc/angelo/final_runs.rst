.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
..
.. SPDX-License-Identifier: GPL-2.0-or-later

Final Measurement Runs
**********************

``tests/python/angelo_agent/final_runs.py`` drives a measurement campaign on a
frozen build of Angelo: a release gate (Angelo only), then a head-to-head
against stock Blender with a Blender MCP add-on and server. It measures nothing
new: every step is a command of an existing harness (``bench_mcp_vs_angelo.py``,
``eval_live_agent.py`` and, optionally, an external Object Mode pilot runner),
run one trial at a time on a quiet machine, and the campaign can stop and
resume anywhere.

.. contents::
   :local:
   :depth: 1

What runs
=========

The steps, their order and their planning estimates are in
``final_runs_plan.py``; ``final_runs.py plan`` prints every step with its
command and estimate. The models are those of ``final_runs_plan.MODELS``.

**Gate** (phase ``gate``, Angelo only), per model: the default task set of
``bench_mcp_vs_angelo.py`` (five trials) and its long set (40 tasks, three
trials), both with every task graded (``--after-failure reset``), then a live
smoke through ``eval_live_agent.py`` (seven gate tasks and eight survey
questions), and an Ask smoke: the default set, one trial,
``--angelo-approval ask``. The gate runs in Auto, the product default; the Ask
smoke keeps the other mode, where every typed edit waits for the tester,
exercised. Every gate step runs parallel edit as shipped
(``--angelo-parallel-as-shipped``, ``--parallel-as-shipped`` for the live
smokes): the switch is left unset, so each trial's Angelo decides by its own
capability check, as for a person. The step builder adds it and refuses a gate
step that sets the switch itself. Each trial's report records Angelo's own launch
line (``parallel_edit``, from its ``run.log``: "Angelo: parallel edit on: ...",
with "(forced at launch)" only when a switch was set). The bar is every task
of every step.

**Head-to-head** (phase ``h2h``, both sides, five trials a step; the
returning-user step is three launches): the default and long sets and the
five mini one-shot tests; on Codex runtimes also the
scene one-shots footbridge, bridge, tree and cottage (`oneshot_tests.rst
<oneshot_tests.rst>`_; the footbridge and the bridge with their unambiguous
briefs, never their ``-conflict`` variants, which are regression checks of
Angelo alone) and the returning-user step (`Cold start and returning
user`_); and, on macOS with ``init --pilot-dir``, the Object Mode pilot cases
(batch edits, duplication, material assignment, node editing), which run
through the pilot's own runner and interpreter and are left out of a campaign
without one.

**The heavy cases**, on every model and both sides, five trials each: the
castle one-shot (``h2h-<model>-oneshot-castle``, one message) and the five
edits of the dense castle scene (``h2h-<model>-scenario-heavy``, five
messages in one chat; `scenario_benchmarks.rst <scenario_benchmarks.rst>`_,
"The heavy scene"). They run with the other long steps, at the end of each
connection's block. Both need their reference folders on the machine first
(``scenario_references.py --scenario oneshot_castle`` and ``--scenario
heavy``, which also makes the heavy scene's 250 MB start file). To run only
them, or one of them::

    $P tests/python/angelo_agent/final_runs.py run --output <campaign> --authorize-billed-runs \
        --only 'h2h-*-oneshot-castle' --only 'h2h-*-scenario-heavy'

The two sides are matched:

* Sides alternate inside every trial, so neither always goes first. Two trials
  never run at once on one machine: they would contend each other's timings.
* Every bench step runs with the same model and prompts on both sides and
  ``final_runs_plan.COMMON`` (one stable working folder, the chat editor's turn
  context, real input ignored in the trial windows).
* Effort (maintainer, 2026-11-12: "Shipping default (high)"): a gate step passes
  no ``--effort``, so each model runs at the app's shipping effort (a new chat's,
  high where the model offers it: ``performance.rst``, "Reasoning effort policy"), and its
  report records the effort the chat resolved (``eval_effort``). A
  head-to-head adds ``final_runs_plan.H2H_EFFORT``, one named effort for both
  sides; ``bench_mcp_vs_angelo`` refuses the shipping default with an MCP side,
  which has no such default to match (``test_native_gate_effort``). Gate numbers
  at the shipping effort are never compared like for like with an earlier
  release's gate at low effort (1.0.11 and before): each is labelled with its effort.
* Both sides get the same window state (``final_runs_plan.window_state``):
  behind other applications where stock Blender honours ``--no-window-focus``
  as Angelo does, and on macOS, where stock Blender activates and opens in front
  whatever the flag, in front for both (``--window-state front``), so a macOS
  campaign takes the screen and runs on a Mac nobody is using. A step with
  Angelo alone stays behind. A campaign whose plan does not record the window
  state cannot be resumed with ``--resume``: its plan differs.
* Neither side's runtime reads project context (``bench_workdirs.py``). A
  client loads the instruction files of its working folder and every parent
  (Claude Code ``CLAUDE.md`` and ``.claude/``, Codex ``AGENTS.md``) and, in a
  git repository, the repository's status. So each runtime works in an empty
  folder from which no ``CLAUDE.md``, ``AGENTS.md``, ``.claude/`` or ``.git``
  is visible: the run folder's own when nothing is visible from it, else one
  under the temp folder (``ANGELO_BENCH_WORKDIR_ROOT`` overrides it), and a
  trial is refused before anything starts when its folder, or the client's
  own home (``$CLAUDE_CONFIG_DIR/CLAUDE.md``, ``$CODEX_HOME/AGENTS.md``), would
  give it context. Angelo's runtimes work in the trial's state folder, moved
  into the trial when done; its Claude Code also runs with
  ``--setting-sources ""``, so no ``CLAUDE.md`` reaches it, though a git
  status still would.

  A run folder inside a checkout would put the checkout's instruction files
  and git status into each side's first message, which enlarges that message
  (by tens of kilobytes for a large ``CLAUDE.md``) and its cost. That is why
  the guard refuses such a folder rather than warning about it.
* Angelo's chats keep the product's default approval, Auto bounded edits: its
  typed bounded edits run without asking, as for a person. ``--angelo-approval
  ask`` (``--approval ask`` for the live eval) measures Ask instead, and
  ``--angelo-always-allow-scripts`` (``--always-allow-scripts``) the person's
  opted-in Always allow scripts; each trial reports the mode its chat had.
* In the head-to-head and the one-shot steps, Angelo runs with the product's
  own Always allow scripts setting (``--angelo-always-allow-scripts``), never
  the chat-level Trusted scripts test switch, because the MCP side runs
  model-written scripts without a prompt. Every report from those steps states
  "scripts allowed" (``bench_integrity.scripts_label``); the gates stay in Auto
  with no script opt-in.
* ``init`` records each step's planned trials per side (``planned_n`` in
  ``CONFIG.json``) before any trial. ``report`` gives each row its planned and
  valid n and lists under ``n_differs`` every arm whose valid n differs (a
  step not run, cut short, run with ``--max-trials`` or rerun), so no number
  is read as the planned comparison when it is not.
* The head-to-head starts only when every gate step is at its bar
  (``run --continue-after-gate-failure`` overrides): a gate below its bar
  changes the candidate and would void every later run.

Cold start and returning user
=============================

The report has two columns, measured on both sides. *Cold start* is a fresh
profile per trial (the bench empties Angelo's state before every trial): no
remembered Codex base, so on the person's own Codex Angelo's first request is
rarely cached, and the background warm-up its first completed turn starts is
counted from the request log. On Angelo's agent runtime there is no base: its
cache-affinity key is per account and prefix, under the per-user secret in
Angelo's data folder, which a trial's own state folder does not hold, so every
trial after a key's first use reads the cached opening (``performance.rst``,
"Cache-affinity keys"). A campaign that must give the same keys on another
machine or user sets ``ANGELO_CACHE_KEY_SECRET`` (64 hexadecimal digits) in
the bench's environment, which ``eval_live_agent.py`` passes to every trial;
keep it out of the results and the journal like any credential.

*Returning user* is the ``returning-<model>-default`` step (Codex runtimes
only). The bench's ``--returning-user`` keeps one Angelo profile over three
launches (``eval_live_agent.py --profile-dir``: Angelo's state with the
remembered Codex bases, the Blender user folders and the connection copy) and
opens a new chat per task; the MCP side opens a new Codex thread per task on
each launch. ``--request-log`` writes every Codex thread call and request to
``qa/requests.jsonl`` (thread IDs, fork source, warm-up flag, each request's
input, cached and output tokens; never a prompt or a credential), and each MCP
task records its thread and first request. Launch 1's first task is the cold
start, the first task of launches 2 and 3 is a relaunch, and the other tasks
are new chats in a running app. ``final_runs_report.returning_columns`` gives,
per side and position, the tasks, how Angelo's chats began (a fork of a warm
base or a fresh start) and the median cached share of each chat's first
request.

Cold start by launch position
=============================

The two numbers are classified by launch position, never by a cache hit (``bench_cold_warm.py``). A trial's first task is a **cold
start** when it is the first chat after a fresh launch, on either side: every
trial of an ordinary step (each is a fresh process pair, scene and session)
and launch 1 of a returning-user step. Launches 2 and 3 of a returning-user
step are **returning-user** starts, reported apart. The provider's prompt
cache can outlive a trial, so a cold start may read a cached opening; the
first request's cache read and write are shown beside it for information.
They come from records each side already keeps: on the MCP side the raw
stream (``claude-stream.jsonl``; on Codex ``codex-stream.jsonl`` or the task's
``first_request``), on Angelo's the Claude Code transcript or, on Codex, the
first chat in the ``--request-log`` log; otherwise the first task's own usage
when it made one request. A value no record gives is unknown, never guessed.

A start's number is its first task's wall time and list price plus every
warm-up of that launch, its wall time and its price, each counted once, and
any time the first message waited for a readied opening (the labelled extra
``--angelo-opening-wait``). The runtime's launch and checks (Claude Code or
the Codex app-server) are inside the first task on both sides; the app's own
launch (Angelo or stock Blender) is outside it on both sides. A first task
whose runtime was already running is marked *prestarted*. A warm-up's wall
time is added in full even when it ran beside the first task, so the number
is then an upper bound.

Angelo's bundled Codex, the cache-keyed agent runtime, sends no warm-up at
all: ``codex_bases.warm`` and ``codex_connect.prepare_opening``
refuse on a process with cache-affinity keys, and a new chat reads the cached
opening through its key (``test_native_cache_affinity.py`` pins this). Only a
stock Codex (``ANGELO_AGENT_RUNTIME=off`` or a development build without the
runtime) still warms up; any warm-up that runs leaves a receipt and is counted.

``SUMMARY.md`` lists every trial's launch, start, first-request cache use,
warm-ups, start number and totals over the head-to-head tasks, then a *cold
start vs cold start* line with both sides' medians and, for a returning-user
step, a *returning user* line. ``bench-mcp-vs-angelo.json`` keeps the same
under ``summary.cold_warm`` and each trial's launch and first request on its
first record (``trial_first_request``); ``report`` gives each step's
``cold_warm``, read from the step's folder for a live eval and for a bench
step recorded before it.

What is recorded
================

Per request: wall time; input, cached, uncached and output tokens; and the
API-equivalent cost at the model's list prices (``model_profiles.py``,
``bench_mcp_vs_angelo.price_records``). ``report`` gives per step and side
the passes, the failures, the median and 75th percentile seconds, the tokens
and the list-price cost, the scripts and the planned and valid n, the
contended trials, the returning-user columns and each trial's start (`Cold
start by launch position`_).

A value a request did not record stays unknown, never zero
(``bench_totals.py``). A step's ``list_price_usd`` and ``uncached_input`` are
``null`` when a request that ran recorded none, with ``*_recorded`` ("n of m
requests") beside them and ``list_price_known_usd``, the list price of the
priced ones; a skipped task sent nothing and adds nothing. The bench's
``SUMMARY.md`` does the same per trial: a trial's API calls or cost is
unknown when one of its tasks ran without it, and a median states how many
trials it covers.

Every comparison is priced on one basis for all its sides, stated once
(``cost_basis``; ``bench_totals.cost_basis``): Claude Code's own estimate
(``provider_usage.cost_usd``, the basis for Claude) when it was recorded for
everything every side ran, otherwise the list price (``list_price_usd``) on
every side. A Codex side records no estimate, so its comparisons are at list
prices on both sides; one Claude task without an estimate moves its
comparison to list prices too. One side's estimate is never compared with
another's list price. A comparison is the bench's ``SUMMARY.md`` (and its
``summary["cost_basis"]``), a step of ``report`` (``cost_usd`` per row,
``cost_basis[step]``), a one-shot test's report or group and a scenario's
scorecard (``cost_compared_usd``).

A price step is per request: a model with one (Haiku 5.5 above 100k prompt
tokens, ``price_step_tokens``) charges its higher rates only for a request
whose own prompt exceeds it. Usage summed over a turn's requests is priced
at the base rates when the sum is within the step, per request when each
request's usage was recorded (Claude Code's stream, Codex's per-update
``last``), at its own tier when the usage says it is one request, and
otherwise not at all; ``list_price_basis`` says which, or why the price is
unknown. Opus 5.5, GPT-6 Astra and GPT-6.1 Sol have no step.

Each cache write is priced at the TTL the provider reported for it, so both
sides are priced on the same basis; on Claude both agree with Claude Code's
own estimate (``provider_usage.cost_usd``) within rounding:

* Claude's usage splits every response's writes into 5-minute and 1-hour
  ones (``usage.cache_creation``). On a subscription Claude Code on the MCP
  side writes 1-hour entries, as Angelo's chats do. On an API-key or team
  route Claude Code's own default is 5 minutes, where a new Angelo chat writes
  1-hour entries (``model_routing.rst``, "Prompt-cache TTL per session"). Both
  sides of a comparison get the same setting, so the launcher starts the MCP
  side's Claude Code with the run's lifetime
  (``bench_mcp_trial.claude_environment``: ``CLAUDE_CODE_PROMPT_CACHE_TTL``,
  the variable Angelo sets for its own chats; ``plan.claude_cache_ttl``), for
  its trials and its warm-up alike, and earlier MCP trials recorded at another
  lifetime are never paired with a run (``bench_integrity.reuse_problems``). The MCP side's ``provider_usage`` carries
  the turn's split (``cache_write_5m_input_tokens``,
  ``cache_write_1h_input_tokens``), summed over its distinct responses in the
  raw stream (``oneshot_metrics.claude_write_split``).
* Writes without a reported TTL are priced at an assumed one: Angelo's
  session TTL, the one each task's receipt recorded (``cache_ttl`` in the
  bench record; for records without it, 1 hour unless ``--angelo-cache-ttl``
  set another; Angelo's receipts carry no split) and, for Claude Code (a
  response without a split), the lifetime the launcher set, or 5 minutes for
  a record from before the launcher set one.
* Codex usage has no split. GPT models have one write rate, which prices
  every write; a Codex-served model with two rates is priced at its
  5-minute one.

Each record's ``list_price_basis`` says which applied, and how many write
tokens were assumed. Pricing every write at the 5-minute rate would
under-price a side whose writes are 1-hour ones. A step recorded without the
split is priced again from its raw streams, sending nothing, by
``bench_mcp_vs_angelo.py --summarize-only <step folder>`` with the step's
``--task-set``, ``--trials`` and ``--model``; ``report`` reads the records as
last priced.

Every failure is kept: a trial a limit cut short is set aside under
``interrupted/``, a contended one under ``contended/``, never deleted.
``JOURNAL.jsonl`` records every trial, pause, refusal and wait with its
reasons, and ``STATE.json`` each step's progress.

A Codex chat's per-request record is its rollout, which Codex keeps in the
profile. The bench copies each Angelo trial's rollouts beside the trial
(``angelo-trial-NN-rollouts``); a step that runs the live eval directly (the
gate7 and survey smokes) copies its one trial's into its own folder under the
same name (``final_runs.eval_rollouts``), and its journal entry lists them
(``rollouts``, or ``rollouts_error`` when the copy failed, which never changes
the trial's result). Claude steps keep no such copy from the live eval.

Cache-read floors
=================

A cache read costs 0.05x input on the launch models, so one silent prefix
break (a timestamp in the instructions, a tool list in another order, a cache
key that changes per process) multiplies a chat's input cost by up to 20 while
every task still passes. ``cache_floor.py`` therefore checks every finished
gate step's prompt-cache reads against floors recorded in
``cache_floors.json``, and a session below its floor is a **cache SEV**: the
gate is not clear (``final_runs.gates_clear``), ``run`` ends with exit code 1
and a ``cache_sev`` journal event, and ``final_runs.py cache --output CAMPAIGN``
prints the check (exit 1 on a SEV). It reads only the receipts Angelo already
writes (each task's ``receipt.usage`` and ``receipt.route``). The rule is the
maintainer's (2026-11-04, "Measure over all calls"), the same for every route
and model:

* a **cell** is platform | route mode | model | variant: the platform is the
  campaign's (``CONFIG.json``; ``unknown``, never gated, without one), the
  variant the task set with the approval mode when it is not the default and
  ``new-chat-per-task`` for returning-user runs;
* **session share**: per chat (one native session), its cached input tokens
  over its input tokens summed over all its measured calls, the first call and
  turns after a long gap included. A turn without usage is left out and
  counted. One request the provider serves without its cache costs only that
  request's part of the session (cut-15's Astra long trial 03: a cold first
  call under the same key and prefix, 95.6% over 40 calls), while a prefix or
  key break lowers every call. The first chat of its cell in each step is
  judged without its first turn (maintainer, "Skip first turn"): it may warm a
  key the provider had expired, and a smoke step's only chat always is that
  chat. A chat below its cell's floor is a SEV;
* **first-call warning**: two or more first calls in one run (one check over
  a campaign's gate steps) that read under 90% of their input
  (``FULL_READ``: full reads sit at 93-97% on all three launch models, partial
  and cold ones at 75% or less) are a **cache warning**: a ``cache_warning``
  journal event and a ``CACHE WARNING`` line, never a failure. The first chat
  of each cell in each step is left out, since it may warm a key the provider
  had expired. The ruling "investigate; block if it repeats" applies to what
  the check raises.

Unknown values are never a SEV, and a cell without a floor is listed as
unfloored, never failed. Each step cell also reports its chats, its lowest
chat and its full misses (later turns that read nothing), for forensics.

**Floors.** For every cell, the lowest session share of any chat across the
passing gate campaigns ``regenerate`` was given, minus 5 percentage points,
rounded down to a whole percent: one rule for every cell. A campaign with a
failed, inconclusive, skipped or unrun gate task is refused; ungraded survey
questions (no check exists) are not failures. The file names its source
campaigns and commits only, never a path::

   python3 tests/python/angelo_agent/cache_floor.py regenerate CAMPAIGN...
   python3 tests/python/angelo_agent/cache_floor.py check STEP_OR_RECEIPT...
   python3 tests/python/angelo_agent/cache_floor.py show STEP_OR_RECEIPT...   # per-chat shares

**A model with no floors yet** (rule set 2026-11-18, before any of its gates
ran; the same for every model, first GPT-6.2 Astra and GPT-6.2 Sol in
2.1.0): its first gate campaign of record on each platform that passes every
gate task is that platform's floor-setting campaign. Its cells are unfloored
while it runs, so no cache SEV can fail it; afterwards ``regenerate`` is run
with the existing campaigns plus that one, under the rule above, unchanged.
Nothing is chosen after seeing the shares: no campaign is left out for its
cache numbers, and no margin or cell is changed for one model. Every later
campaign is checked against those floors. Its first-call warnings still
apply, as on every campaign.

The checked-in floors are per platform (maintainer, 2026-11-04, "Skip first
turn + per-platform floors") and come from every passing gate of record on
disk: 63 campaigns (32 macOS, 31 Windows) of 1.0.0-1.0.9. Dry runs,
smoke-only runs, head-to-heads, rehearsals, moved-aside attempts and that
day's runs are left out, and so is any campaign with a failed gate task. The
file names each campaign and its commit. The floors are 73-93%. The lowest
(73-76%) are the Codex ``default`` cells and Windows Sol's ``approval-ask``
and ``long`` cells: short chats where one request the provider served without
its cache lowers the whole chat.

The validation left one release out at a time: floors from the other
releases, checked against every campaign of the held-out one. 61 of the 63
passed:

* 1.0.0 12/12, 1.0.1 3/3, 1.0.3 9/9, 1.0.5 7/7, 1.0.9 9/9.
* 1.0.2 2/3: macOS Sol survey-questions, 87.9% against 90%. Its
  ``view_check_cropped`` turn read 30,720 of 63,292 tokens over two requests.
* 1.0.4 19/20: Windows Sol approval-ask, 78.1% against 90%. Its ``transform``
  turn read nothing, under a minute after the previous turn.

Both are one request in a short smoke. The rule has no "leave out the lowest
turn", so in a chat of six to eight turns one request costs 13-17%. That is
reported to the maintainer; the rule was not changed after the results. A
synthetic broken prefix (only the first 3,072 tokens matching) fails on every
route, and a single provider cold first call passes
(``test_native_cache_floor.py``). Routes without gate receipts (the API-key
and team routes) have unfloored cells. Regenerate the floors after a gate-set
or toolset change that moves the reads, from passing gates only, and say why
in the review.

The candidate
=============

``freeze`` makes one frozen copy of the built app (a clone on APFS), never
overwritten and checked against the source file by file. ``RECEIPT.json``
records its executable's digest, a digest of the whole inventory and
``--version``. Every step checks the executable again and a real run checks
the whole inventory, so a rebuild during the campaign cannot mix conditions.

``init`` refuses pilot configs whose Angelo is not the frozen candidate, whose
stock Blender differs from ``--stock-blender``, or that point at a rehearsal
freeze. ``init --rehearsal`` marks a rehearsal campaign, which ``run``
refuses. ``run`` also refuses a checkout with uncommitted changes, because the
harness code a trial loads must be the campaign's commit.

The quiet machine
=================

Before every trial the 1- and 5-minute load averages must be at or below the
threshold (``--load-threshold``, 6 by default; on Windows the busy cores) and
no other heavy process may run: a build or test tool by name or another
harness; and programs outside the run may not use more cores together than the
threshold (a single resident desktop program near one core is no contention by
itself) (``final_runs_load.py``). Otherwise the run
pauses, writes ``paused`` with the reasons to ``JOURNAL.jsonl``, and resumes
when the machine is quiet (``resumed``); after six hours busy it stops (resume
later). While a trial runs, the load, the other heavy processes and the cores
used outside the run are sampled every 5 s into ``<step>-load.jsonl``, and the
trial's record says whether it was contended: a heavy process ran, or programs
outside the run used more cores than the threshold. The load average alone
does not decide it, as it includes the trial's own work (a one-shot's final
render uses every core). A contended trial is set aside and run again, once
by default (``init --contended-reruns``); a second contended run is kept and
marked, and ``report`` lists it.

What the guard cannot read is unknown, never quiet: a process list that
failed (``ps`` or PowerShell raised, timed out, exited with an error or
printed nothing) or a Windows load without a reading. Before a trial that
refuses the start with the reason ("the process list could not be read"),
and the run keeps waiting and retrying as for a busy machine, journaling the
reason, until it can read the machine or the six-hour limit stops it. A
sample taken while the list could not be read counts toward
``unreadable_samples`` and makes its trial contended, so it is run again.

An indicative snapshot on a busy machine (never the measurement itself) passes
``run --ignore-load``: no trial waits, every trial's journal entry records the
load and the heavy processes at its start and says ``load_guard: ignored``,
and a start a harness refuses is tried again after two minutes. Initialize
such a campaign with ``--contended-reruns 0`` (every trial would count as
contended) and cap it with ``--max-trials N`` where a step needs fewer trials.

Resume, stop and provider limits
================================

Run ``run`` again after any interruption: finished trials are skipped, a trial
cut short is set aside and run again (the harnesses' ``--resume`` and
``--max-new-trials 1``). ``touch <campaign>/STOP`` ends the run after the
current trial; ``--stop-after-hours H`` starts no trial after ``H`` hours.
``--retry-failed`` tries again the steps a start problem stopped.

A run never ends as finished when a step it counts as done sent no message:
the last trial of a live-eval step whose record says ``messages_sent`` 0 (it
stopped before its first message, for example a harness defect) measured
nothing. ``run`` then prints ``NOTHING SENT`` with those steps, journals
``nothing_sent`` and exits 6 (``final_runs.silent_steps``), whether the trial
ran now or in an earlier run whose ``STATE.json`` the campaign resumed. Read
the trials' ``run.log``, fix the cause, and start a new campaign (`One
campaign per run`_).

One campaign per run
--------------------

Resuming continues one run. A different run, such as the other arm of a
before/after comparison on the same candidate or a run after a harness fix,
gets its own campaign folder: another ``--output`` on a workstation, and on a
Windows machine ``ANGELO_BENCH_CAMPAIGN=<name>`` (lowercase letters, digits and
``-``, at most 48) on every ``bench`` request of that run. The machine's
campaign folder is then ``campaign-msi-<sha12>-<name>`` instead of
``campaign-msi-<sha12>`` (`What a machine holds`_), and so is its copy in the
bucket. The name is written on every send, empty when unset, so an earlier
request's never carries over; the release gates set none.

A machine can keep a second sign-in in a store of its own beside
``C:\angelo\bench\connections``, such as ``claude2-connections`` holding one
Claude connection. A request uses it with
``ANGELO_BENCH_CONNECTIONS=<name>-connections``, which is written on every
send in the same way. Discovery and ``check-sign-in`` then ask only for the
subscriptions the selected steps use. A named store that no ``-SignIn`` marker
names is checked for the subscriptions it holds, by their CLIs' unbilled
checks (``check-sign-in --stored-accounts``). When they pass, its
``SIGNED-IN`` marker is written, and prep keeps it as it keeps any other.

A campaign uses two connections, one Claude and one ChatGPT. A provider rate
or usage limit (harness exit code 3) blocks that connection's steps for an
hour while the other connection's steps continue. Inside each phase, steps
alternate between the two connections and short steps come before long ones,
so one connection's limit recovers while the other runs and an early stop
still leaves results. Before each step on the ChatGPT connection (the Codex
runtime) the driver reads its rate-limit window without a model request
(``account/rateLimits/read``, also printed by ``headroom``) and, above 95 %,
waits for its reset so no trial is cut short, unless the account's credits pay
past the window (``credits.hasCredits`` or ``unlimited``, no spend control
reached): its requests then run on, charged to the credits, and the journal's
``chatgpt_window`` line says ``credits_cover``. For the same reason a Codex
turn that completed while ``rateLimitReachedType`` was set on such an account
is not limit evidence (``eval_provider_limits.codex_limit``). Claude Code has
no such read.

A provider that refuses the account before its first model request (a sign-in
that expired, an auth error: the chat's connection or setup fails and the turn
records no model request) leaves an invalid trial too, ``invalid:
"provider_refused"``, never a failure: it is left out of every pass rate,
counted in ``invalid_trials``, and the harness stops with exit code 7
(``eval_provider_limits.REFUSED``). Its step is not finished, so it runs again,
and ``run`` stops the whole campaign at once with exit code 7, printing
``PROVIDER REFUSED on <machine>: the <account> account ...``: every later step on
that account would be refused the same way. Sign the account in again, then
run again.

Commands
========

From a clean checkout of the candidate's commit, a pinned, detached run
worktree nobody merges into (``oneshot_tests.rst``, "Pinned run worktrees":
the Angelo side imports this checkout's add-on, and the bench refuses one that
is not the app's), with the Python the harnesses use (``P``)::

    P=<the harnesses' Python>
    $P tests/python/angelo_agent/final_runs.py freeze --source <built Angelo app> --into <candidate folder>
    $P tests/python/angelo_agent/final_runs.py init --output <campaign> --candidate <candidate folder> \
        --connections-dir <connection store> --codex-home <signed-in Codex profile> \
        --claude-connection <id> --chatgpt-connection <id> \
        --stock-blender <stock Blender> --mcp-server-dir <Blender MCP server> \
        --mcp-addon-dir <Blender MCP add-on> [--pilot-dir <pilot runner> --pilot-python <its Python>] \
        [--only GLOB ...]
    $P tests/python/angelo_agent/final_runs.py plan --output <campaign>       # order, commands, estimates
    $P tests/python/angelo_agent/final_runs.py dry-run --output <campaign>    # no provider
    $P tests/python/angelo_agent/final_runs.py headroom --output <campaign>   # rate-limit windows, no model request
    $P tests/python/angelo_agent/final_runs.py run --output <campaign> --authorize-billed-runs \
        [--phase gate|h2h] [--only GLOB] [--stop-after-hours H]
    $P tests/python/angelo_agent/final_runs.py status --output <campaign>
    $P tests/python/angelo_agent/final_runs.py report --output <campaign>

``init --only`` scopes a campaign to the steps its globs select. A scope whose
steps all run Angelo's side alone (the gates and smokes) needs no stock Blender
and no MCP add-on or server, so ``--stock-blender``, ``--mcp-server-dir`` and
``--mcp-addon-dir`` may be left out; ``CONFIG.json`` records ``scope`` and
``mcp_side``, and a later selection that runs the MCP side on such a campaign
is refused. ``final_runs_plan.py needs --platform P [--only GLOB ...]`` prints
whether a selection runs the MCP side, without a campaign.

Every billed step reads its profile's account first (``provider_accounts.py``):
the Codex profile must be signed in to the dedicated evaluation account, and a
Claude step's profile to the account ``ANGELO_TEST_CLAUDE_ACCOUNT`` (an email or
account UUID) names. Export it before ``run`` or ``dry-run --depth preflight``; nothing
records which Claude account is right, so a Claude step without it refuses.

``init --discover-connections`` uses the one Claude and the one ChatGPT
subscription connection in ``--connections-dir`` instead of naming them
(``--claude-connection`` and ``--chatgpt-connection`` take their IDs, as do
``ANGELO_FINAL_RUNS_CLAUDE_CONNECTION`` and
``ANGELO_FINAL_RUNS_CHATGPT_CONNECTION``; nothing defaults them).
``prepare-connections --connections-dir <connection store>`` creates the two,
unsigned, each with its own CLI profile, and ``check-sign-in --connections-dir
<connection store> [--account claude|chatgpt]`` checks that each one's CLI
profile is signed in (existence of its sign-in files only; nothing is read or
sent). ``run`` sends model messages on those connections, so it refuses
without ``--authorize-billed-runs``; every other action sends nothing.

A pay-per-token API-key account (``final_runs_plan.API_KEY_ACCOUNTS``: ``gemini``,
for the Gemini 4 Carbon and Gemini 4 Neon gates, Windows only) has no subscription to sign in. Its one connection
runs in place from a folder that holds only it, where its owner saved the key in
Angelo's AI Providers (``ANGELO_CONNECTIONS_DIR`` set to that folder), so the key
stays in that folder's key-store item and is never copied or read by the harness:
``init --gemini-connections-dir <folder>`` (with ``--gemini-connection <id>`` or
``--discover-connections``) and ``check-sign-in --account gemini
--gemini-connections-dir <folder>`` (the connection's existence; whether its key
loads is the trial's own check, which sends nothing without it). Its steps pass
``--allow-api-key-connection`` (``--angelo-allow-api-key-connection`` through the
bench) and never the ChatGPT ``--codex-home``; ``init`` asks only for the accounts
the selected steps bill, so a machine running only Gemini steps needs no
subscription. The live harness accepts every coding API-key mode of the provider
registry (``eval_live_agent.API_KEY_MODES``).

On the Windows VM the trials run as ``angelobench``, recreated at every request,
so no key saved in its Credential Manager outlives one. The maintainer stores the
key once in Secret Manager (``angelo-bench-gemini-key`` in the VM's project) and
grants the VM's service account ``roles/secretmanager.secretAccessor`` on that one
secret; ``ANGELO_BENCH_GEMINI_SECRET_NAME`` names it to ``gcp_windows_validate.sh``
(an ``angelo-bench-...`` name, never the key: anything else is refused without
being shown), which writes metadata ``angelo-bench-gemini-secret`` on every send
(empty when unset). The key is loaded only when the selection bills the account
(``final_runs_plan.py needs``: ``api_key_accounts``, kept in ``facts.json``):
before init the session runs ``bench_api_key.py load`` (``Use-GateKey``), which
removes any item an earlier request left, keeps the folder
``C:\angelo\bench\gemini-connections`` at its one Gemini API connection, reads
the secret with the VM's own token and saves the key in that connection's
Credential Manager item (the one AI Providers saves), held only in that process's
memory; ``unload`` (which needs no secret, so it runs for every billed account)
deletes the item in the session's ``finally``, and a failure there is written to
the session's DONE line. A request the VM's stop ends mid-run skips both, so each
stage start and end signs a bench user out, waits up to two minutes for Windows to
unload its profile and removes it, or else deletes its credential vaults
directly (``Remove-BenchUser``); anything that stays is put in the request's
result, which fails it. A selection
that bills the account without the metadata, scopes without ``cloud-platform``,
the API turned off, a missing binding, secret or version, a disabled version and a
value that is not one key each stop the session with a message saying which.
``bench_api_key.py check`` proves the secret is readable without saving it.

Secret Manager accepts only the ``cloud-platform`` access scope, and any process
on a VM can ask its metadata server for the VM's token, trial agents included.
So only the VM that runs the account's gate (the Windows test VM for
Carbon) has that scope; the others keep ``devstorage.read_write``. On that VM,
any process of any request (an Astra-only one included, which loads no key)
can read the secret itself once the VM has the scope: loading by selection
limits the Credential Manager copy, not access to the secret there. Changing a
VM's scopes needs it stopped (``gcloud compute instances set-service-account``)
and is the maintainer's. Use a bench-only key with a quota or budget cap.

``dry-run`` checks every step without a provider, deeper with ``--depth``:
``plan`` runs each step's plan-only form; ``preflight`` also each harness's
pre-start checks (executables, sign-ins, connection, folder); ``launch`` also
each runtime's MCP side with no model; ``full`` (the default) also every
one-shot set's scripted-model run on both sides (`oneshot_tests.rst
<oneshot_tests.rst>`_, "Dry run") and the pilot's no-provider smoke. A
scripted run drives both MCP clients, Claude Code and Codex, whatever its
step's runtime, so it names both executables from the campaign's
``CONFIG.json``; a step's own command names only its client.

On Google Cloud Windows machines
================================

A campaign can run entirely on Google Compute Engine Windows machines, so no
desktop computer is held for it. ``scripts/angelo/gcp_windows_validate.sh``
drives each machine from a workstation with a signed-in ``gcloud``. It takes
``ANGELO_GCP_PROJECT`` (your Google Cloud project), ``ANGELO_GCP_ZONE`` (a
zone with T4 GPUs) and ``ANGELO_GCP_NAME`` (the machine's name, ``<machine>``
below; its network, firewall rule, service account and default bucket,
``<project>-<machine>``, are named after it). ``ANGELO_GCP_MACHINE`` sets the
machine type (``n1-standard-16`` by default) and ``ANGELO_GCP_GPU`` whether it
has a T4 virtual workstation GPU (1 by default). The machine sits in its own
network with no inbound rule except IAP's RDP range, and powers itself off
after each run. ``ANGELO_GCP_DRY_RUN=1`` prints what a ``bench`` or ``clone``
command would send and start, and changes nothing.

Several machines can share one campaign plan, each running a subset of its
steps (`Several machines`_).

**The GPU preference.** On the GPU test machines every side of every trial
renders Cycles on the GPU, set the same way (``tests/python/angelo_agent/
bench_gpu.py``; the maintainer's rule, 2026-10-21). Before the trial starts,
the trial's own Blender, Angelo's in ``eval_live_agent_session.py`` and stock
Blender's in ``bench_mcp_blender_startup.py``, lists Cycles' devices. It selects
OptiX (CUDA when OptiX lists none) with the GPU enabled and the CPU not, saves
the trial's own preferences, and sets every scene, including files opened
later, to device GPU. The receipt's ``gpu_preference`` holds the resulting
device line, such as ``Cycles OPTIX: Tesla T4; scene device GPU``. A trial
whose Blender lists no GPU fails at setup; nothing falls back to the CPU
silently. Angelo's own device setup leaves a backend someone set alone, so
both sides keep this choice.

``ANGELO_BENCH_GPU`` (``require`` or ``off``) is on by default on Windows and
off elsewhere. The process that starts a run decides it once and gives every
child the same value, so a Windows machine without a GPU must set it to
``off``. The unbilled runs check the device line: ``--dry-run-mcp`` reads it
from the stock Blender's ready file. ``--preflight-only``, which is the A/B
driver's dry run, and ``--dry-run-scenario`` start each side's own Blender in
the background for it. The line must name ``ANGELO_BENCH_GPU_EXPECT``, or else
the GPU ``nvidia-smi`` lists (``Tesla T4``).

What a machine holds
--------------------

``scripts/angelo/windows_final_runs.ps1`` (``Prepare-Bench``, with
``windows_bench_tools.ps1``) installs these once, checks them every time, and
installs stock Blender and the MCP side only when a step the machine runs
(``angelo-bench-only``) runs the MCP side (``final_runs_plan.py needs``): a
gates-only machine never downloads stock Blender (in the 1.1 rehearsal its
5.3.0 build was not yet published and every gate preparation failed on it). It
records every version and SHA-256 in ``C:\angelo\bench\state\facts.json``
(copied to the machine's bucket after each session):

* Claude Code from npm (``@anthropic-ai/claude-code``) at the comparator's
  version (``ANGELO_BENCH_CLAUDE_VERSION``, by default ``claude --version`` on
  the workstation): the package's native ``claude.exe``.
* Stock OpenAI Codex, unpatched, the MCP side's comparator:
  ``codex-package-x86_64-pc-windows-msvc.tar.gz`` from the GitHub release of
  the agent runtime's pinned version (``ANGELO_BENCH_CODEX_VERSION``), checked
  against the SHA-256 GitHub publishes for it and OpenAI's signature.
* Stock Blender 5.2.2 from ``download.blender.org``, the current stock release
  and the Angelo build's own base (a portable archive; nothing is installed;
  ``ANGELO_BENCH_STOCK_URL`` names another). ``facts.json`` records the
  archive's SHA-256 (``zip_sha256``); for ``blender-5.2.2-windows-x64.zip``
  Blender publishes
  ``3849d17a682cba006075aaa3f3597ecb5c9c30ec31035b2e092c53e40679b535``.
* The workstation's MCP add-on and server, byte-identical, with their
  dependency versions on CPython 3.14.0 through ``uv`` (``final_runs_mcp.py``;
  ``ANGELO_BENCH_MCP_RUNTIME`` names the frozen runtime, and the bundle
  travels as ``gs://<bucket>/bench/mcp-runtime.tar.gz``). The runtime brings
  its own interpreter (uv's build, in the runtime's ``python`` folder) and
  copies every package file: the stage installs it as SYSTEM, and the bench
  runs as its own user, who cannot read an interpreter in SYSTEM's profile
  (uv's default folder, where the server would exit before its first line).
  An install without its own interpreter is made again. The bundle is
  byte-identical for the same runtime, so every send of an unchanged runtime
  finds the one install (``mcp-<digest>``) a campaign's ``CONFIG.json``
  names. The dry run's server probe keeps the server's stderr
  (``mcp-server-stderr.log`` beside it) and names it when the server ends
  before answering.
* The one-shot tests' source picture (the tree and the cottage cut their
  references from it; ``SOURCE_IMAGES`` pins its name and SHA-256). It is
  never in the repository and never public: it is uploaded once to the
  machine's private bucket with::

     scripts/angelo/gcp_windows_validate.sh oneshot-sources <folder holding it>

  which refuses a bucket without uniform bucket-level access, without
  enforced public access prevention or with an ``allUsers`` or
  ``allAuthenticatedUsers`` binding, checks the folder against the tests'
  pins (``final_runs_sources.py``) and uploads only the pinned files to
  ``gs://<bucket>/bench/oneshot-sources/``. ``clone`` copies them into the
  clone's own (equally private) bucket. Each stage downloads them to
  ``C:\angelo\bench\oneshot-sources`` (kept when it already holds the
  pinned files), ``Prepare-Bench`` checks them again, and the bench session
  runs with ``ANGELO_ONESHOT_SOURCES`` pointing there. Never make a public or
  signed URL for it.
* Node.js LTS, Python 3.13 and uv.
* The candidate: the build's MSI (``ANGELO_BENCH_CANDIDATE_MSI``), installed,
  its install folder frozen (``final_runs.py freeze``) and uninstalled again;
  the harness runs with the frozen app's own Python. This install alone is
  for all users (``ALLUSERS=1``, Program Files), though people get a per-user
  install: the bench stage runs as SYSTEM, which has no person's profile to
  install into, and the install only provides the files to freeze. The
  frozen copy is byte-identical either way and runs from the bench's own
  folder, and the product is uninstalled again, so the install scope does
  not change what is measured. The copy is staged in a private folder (so
  nothing another account can change is launched while it is checked), then
  published by one rename and reset to inherit the bench's access, so the
  bench user can start it: Python's temporary folders are owner-only on
  Windows and a rename keeps that. Every preparation resets the frozen copy
  in use again, which repairs freezes published before.
  Without an MSI, ``bench prep`` builds the commit (the ``release`` stage)
  and freezes that build.

The two CLIs live outside the bench, in ``%ProgramFiles%\AngeloBenchCli``
(``windows_bench_cli.ps1``; maintainer ruling 2026-12-01): Angelo runs a CLI
only where no account but SYSTEM, Administrators, TrustedInstaller or the
running user can change it (``cli_windows``), and the bench group may change
everything under ``C:\angelo\bench``. The folder and each CLI's folder are
owned by Administrators, SYSTEM and Administrators write, Users read and
execute; what they hold inherits only that. Every preparation puts that back,
reads it back and records each CLI folder's owner and access list in
``facts.json`` (``tools.claude.acl``, ``tools.codex.acl``). npm and the Codex
download are staged, checked and unpacked in an administrators-only folder
there, never in the bench; npm, node, ``tar`` and ``icacls`` run by full path
from Program Files and System32, and the preparation's own PATH (SYSTEM) holds
no folder under the bench. Each install records its files' SHA-256
(``PROVENANCE.json``), checked at every preparation; an install without that
record, or one whose folders did not carry the ruled access before the
preparation repaired them, is made again. Links (junctions, symbolic links,
files with a second name) anywhere in these folders are refused, and the
read-back checks every entry whole (account, rights, how it applies): the two
folders carry the ruled list, everything below inherits exactly that list and
nothing of its own. The machine PATH is then written once, with this
preparation's CLI folders first and only the folders CLI installs registered
taken off (``bench\cli``, ``bench\codex-stock-<version>``, the CLI root). ``bench_cli_trust.py`` loads
Angelo's own ``windows_private`` and judges every program the installs
recorded (each must be accepted as itself) and the copies Angelo's PATH search
would start (``cli_windows.which_trusted``'s order and result); its verdict is
in ``facts.json`` (``tools.cli_trust``). The session judges them again as the
bench user, with the candidate's add-on, before any key or trial; its verdict,
or why there is none, is uploaded as ``cli-trust-<campaign>-<request>.json``. A
resumed campaign whose ``CONFIG.json`` names other programs (or none) is
refused, before any key loads and again before the run (each field by its exact
name), and the run reads only the file checked
(``ANGELO_BENCH_CHECKED_CONFIG_SHA256``). The session, the sign-in and pre-boot read the receipt the preparation
also writes to ``%ProgramFiles%\AngeloBenchCli\bench-facts.json`` (bench user:
read only; replaced, only when it changed, by one atomic rename once complete
and read back), and only
while that file and folder carry the ruled access;
pre-boot runs the recorded CLIs only once they pass. Stated limit: the session
judges with the candidate's own interpreter and add-on, verified at the
preparation (``verify-msi``) but in the bench's folder, as the run itself. To
make a change visible, the preparation copies the receipt's
``inventory_sha256`` into ``facts.json`` (``candidate_source``) as SYSTEM, and
every session ends by recording the candidate as it is then
(``final_runs_freeze.py inventory-record``, uploaded as
``candidate-inventory-<campaign>-<request>.json``) for the release kit to
compare with that anchor.

Further stated limits (release coordinator, 2026-12-01: those that need a
deliberately malicious actor on the gate VM are not fixed in 2.2.0; the others
occur only during recovery or an operator's edit, and none occurs on a normal
boot). A session that starts while a later boot reinstalls a damaged CLI cache
overlaps the reinstall: it may fail on a missing file, or pass its placement
check (which does not rehash) before the old files are removed; a session
command reads the receipt again by name, so it can see a newer one. An actor
who can already change an exposed CLI tree could race its repair between the
link scan and the ACL write. Provenance records are written by administrators
only; an entry that is not a digest string is left out of the programs listed
from provenance (a required one makes the session refuse, and the programs the
preparation's verdict names are judged regardless). A ``CONFIG.json`` replaced while keys load is checked and
bound again when it names the same four programs and refused otherwise, and
the session's trust record may already say ``ok`` when that check refuses. Any
change after the last check makes the next read refuse: before the run, the run
refuses; after a run that read it, ``status`` or ``report`` refuse while
``DONE`` keeps the run's exit code. Two
cases the receipt does not show, because the candidate is in the bench user's
folder: files changed during a campaign and restored before the session's last
step, and, while the post-run record is being taken, an app folder replaced by
a byte-identical copy under another name with the receipt pointed at it (the
record takes the app's path from the receipt; a replacement that removes the
recorded Python leaves the record ``ok: false``). The executable is checked at every step and the whole inventory
when a billed run starts.

Per machine, in order
---------------------

1. **Candidate and harness.** With the candidate's commit checked out (a bench
   send carries the commit, and ``run`` refuses any other tree) and the
   candidate's MSI on the workstation::

      ANGELO_GCP_NAME=<machine> ANGELO_BENCH_CANDIDATE_MSI=<the MSI> \
        ANGELO_BENCH_MCP_RUNTIME=<the frozen MCP runtime> \
        scripts/angelo/gcp_windows_validate.sh bench prep

   It installs and freezes the candidate, then waits
   (``ANGELO_BENCH_SIGNIN_MINUTES``, 60) and says "READY FOR SIGN-IN". A
   machine signed in before keeps its sign-in: the stage checks the accounts
   its ``SIGNED-IN`` marker names again (``check-sign-in``, existence only),
   keeps the marker and ends, and ``bench prep`` says "SIGNED IN ALREADY"
   instead; an incomplete sign-in is asked for again. READY is said only when
   the stage is still waiting a minute after it posted ``SIGN-IN-READY``
   (``ANGELO_GCP_READY_SETTLE_SECONDS``, 60), and ``bench prep``, like every
   ``bench`` and ``wait-off``, exits 0 only when the stage's exit code (the
   bootstrap's ``DONE``) is 0: a stage that fails after READY is reported as
   "NOT READY" with its exit code.
2. **Sign-in**, once per machine (`Signing in`_), for the connections whose
   steps the machine runs.
3. ``bench dry``: every unbilled check of the campaign in a desktop session.
4. ``bench run --authorize-billed-runs``, with the machine's steps in
   ``ANGELO_BENCH_ONLY`` (globs separated by spaces, as ``run --only``) when
   it runs only part of the plan.
5. **Stopped.** ``bench run`` waits for the session's end, then confirms the
   machine is TERMINATED, stopping it if it is not; ``status`` must say so. A
   session ends after ``ANGELO_GCP_BENCH_HOURS`` (7): ``bench run`` again
   resumes the campaign. ``bench wait`` re-attaches to a running session.

One boot for a signed-in machine
--------------------------------

``bench prepdry`` is ``bench prep`` and ``bench dry`` in one request: the
preparation, then the dry run's desktop session, without the shutdown and the
second boot between them. It needs a kept sign-in and refuses without one,
saying so; a first sign-in still goes through ``bench prep``.

A machine can also boot and check itself while the candidate is still being
built (pre-boot). ``ANGELO_BENCH_CANDIDATE_WAIT_MINUTES=N`` with ``bench
prepdry`` (or ``prep``) and no ``ANGELO_BENCH_CANDIDATE_MSI`` sends the tree,
boots the machine and returns once it reports ``PREBOOT READY``, after these
checks, each of which ends the run with its reason when it fails:

* the sign-in its marker names is still there (``check-sign-in``);
* no Angelo is installed (the install folder is empty and no Angelo is
  registered for uninstall): a candidate is installed only while it is frozen;
* stock Blender is as the selected steps need it: none without the MCP side,
  otherwise the stock URL's version, and an unpacked copy reports it.

Keep the complete value printed after ``PREBOOT REQUEST:`` by that wait. Pass
it as one quoted argument to ``bench deliver MSI PREBOOT-REQUEST``. The guest
publishes ``ready-v1|<source_nonce>|<full_commit>`` with one LF under
``result/PREBOOT-READY``. The host verifies those bytes at a live object
generation. The printed request ties the project, zone, VM name, bucket, VM
ID, lease generation, boot nonce, full commit and full lock together. Keep
this same value for a retry if the upload succeeded and metadata is still
unnamed. After delivery has named its candidate, resume with ``bench wait``.
The launcher checks that the same request is still ready and has no candidate
both before uploading and before naming the candidate in metadata. A
same-slug successor needs its own ready request. A machine that gets no
candidate within N minutes fails its run and powers itself off. The waiter
stops a boot that misses ``ANGELO_GCP_PREBOOT_READY_MINUTES`` (30).

Windows request ownership and recovery
--------------------------------------

A Windows workstation command takes an operation guard at
``gs://<bucket>/angelo-windows-operation`` before changing a VM or its shared
inputs. A request also holds ``angelo-windows-lease`` in the same bucket
through boot and processing. The VM's ``angelo-lock-generation`` metadata
records that lease generation. Both objects use create-if-absent writes.
Cleanup checks the live generation and the exact record before issuing a
generation-matched delete. Read-only status, logs and fetch do not need a
guard. Waiters can release their operation guard while polling. They acquire
it again and verify the same lease generation, lock and exact boot source
nonce before stopping the VM or clearing its lease.

Provisioning with ``up`` or ``clone`` first uses the operation guard in the
standard ``gs://<project>-<vm>`` bucket. Use the Compute project ID. This
bucket is the common reservation even when an invocation selects a different
data bucket. It also serializes same-name targets in different zones because
their network and service account names are project-wide. The launcher can
create the standard private bucket if it is missing and the workstation
identity has permission. Both buckets must be accessible to the workstation
identity. Existing VM commands continue to use the VM's effective bucket for
request and data operations, including an existing custom bucket selected with
``ANGELO_GCP_BUCKET``. An unresolved create retains the canonical guard and its
generation across invocations. Even an absent Compute listing cannot clear it.

For cut-kit preboot, give the initial command a unique
``ANGELO_VM_LOCK_SLUG=cut220-<request-id>`` and set
``ANGELO_GCP_OWNERSHIP_RECEIPT`` to an unused absolute file path. The launcher
publishes a private six-field JSON file after source and metadata readback,
before the shared runtime upload and start. The fields are ``vm``, ``zone``,
``project``, ``commit``, ``lock`` and ``source_nonce``. Keep the file after the
command exits. In a new shell, reuse the same project, zone, VM, effective
bucket, slug and receipt path for ``bench deliver``, ``bench wait``,
``wait-off``, ``wait-preboot`` or a request-scoped ``stop`` or ``release``.
Delivery needs a running machine waiting for its candidate. The launcher
checks the full receipt identity against the reserved request and current VM
metadata, including the source nonce. A cut-kit caller can use
``bench deliver MSI`` with its retained receipt and its own local readiness
record. The receipt proves publication. VM status and result objects show
whether the stage ran. A successful
``release`` writes the command queue's release marker. The request lease is
cleared after ``stop`` or ``wait-off`` confirms the VM is off, or by an explicit
``unlock`` when off. Each invocation can return exit 3 on an ownership conflict
or unverifiable operation.

An interface-4 sender has the literal line
``# ANGELO_GCP_REQUEST_OWNER_INTERFACE=4`` in its committed launcher. Pin
and review the exact detached sender commit independently of the release cut
when tooling is carried by a separate sender. Set
``ANGELO_GCP_EXPECTED_SOURCE`` to the sender's full 40-character commit for a
pinned send. The sender checks the checkout before reservation and checks it
again under the operation guard before writing the lease. Ordinary sends
without the variable select their current commit. The Git pack, archives,
fixed receive helpers, startup script, queue loader and published queue tool
all use the selected commit. The workstation stages tracked helpers as Git
blob bytes in its private journal and checks the LFS payload against the
selected tree's pointers. Bench preparation also uses the runtime version
config and packaging helpers from the selected commit. The guest checks the
queue manifest's full commit and the boot's queue digest. A pinned hold
requires both the loader and a full boot digest in metadata. Its fallback
requires a verified copy of the same boot cut and digest. A held ``sync``
records its newer source in the guest's source proof while the boot metadata
continues to identify the original boot.

The previous ``angelo-lock`` value and ``LOCK-<slug>`` object remain visible to
older workstation scripts. New scripts accept the old marker with the exact
metadata lock followed by the VM name and the old MCP form containing the lock
alone. Both forms end with a newline. A legacy caller can adopt its own held
metadata lock and keep the exact lock value. A new legacy ``redo`` requires the
VM to be off before replacing its shared source, runtime or results. It
conditionally replaces the request lease generation with one that names its
intended boot nonce, even when the commit and lock slug are the same. The
new nonce reaches boot metadata after clearing the predecessor's shared
results. A confirmed pre-start failure records its own failed dispatch and
releases its exact lease with the VM off, including under a kit-held guard
and before any receipt was published. The kit can close the receipt-less
request once its guarded stop verifies the cold, unowned VM and the journal
has no pending write. The MCP wrapper restores its own metadata before
releasing its lease. Fresh status and matching waiters report the failed
dispatch. The private journal retains the predecessor boot and lease
identity and any captured terminal bytes, including CRLF. Continuing queue
commands and waiters keep the lease generation, lock, boot nonce and full
commit they joined. A held ``sync`` retains the boot's source folder while
sending its own delta. Replacement sends retain the predecessor's source
folder while pruning older folders with the sender's exact nonce format. A foreign legacy
marker can be pruned only after its timestamp is old enough, every listed
reader is off, and deletion can be pinned to the verified generation. An
unreadable timestamp, marker, metadata read or list
does not admit a writer. The fixed operation guard and request lease do not
expire by age. Legacy scripts coordinate only through the old fields and can
bypass the new fixed objects during admission. Drain old writers and any
pre-existing receipt sessions before enabling the new protocol. A receipt
issued by an older launcher has no reserved generation to resume here. The
Compute listing covers all zones in the selected project. Coordinate other projects or direct console and
``gcloud`` changes outside the launcher.

The launcher writes a private ``angelo-win-ownership.*`` recovery directory
before submitting an ownership write or lifecycle operation. It reports the
path on unresolved failures. It defaults to the receipt's parent for opt-in
requests and the system temporary directory for legacy calls. Set
``ANGELO_GCP_RECOVERY_DIR`` to an existing directory to retain recovery
evidence elsewhere. A successful gcloud completion permits normal cleanup. A
lost or failed reply can leave the exact operation guard in place, even when a
status read shows the VM off. Use the journal to identify the target, expected
record, generation when known and last pending action. An operator must
reconcile the relevant Compute operation or Storage write and verify the live
record and generation before retiring an orphaned guard. If Compute or Storage
cannot establish the outcome, leave authority in place and escalate. Use a
generation-matched removal for the verified guard. A confirmed request that
still owns the same lease can then be resumed through the usual commands. An
incomplete metadata and lease pair also needs reconciliation under the
retained guard. For a rejected create that never produced an instance,
reconcile its unused data-bucket lease and compatibility marker by their
exact generations before reusing the bucket. The live MCP wrapper keeps both
bucket guards through a bucket move and restoration. Its original metadata is
saved in the private recovery directory.

Under the VM request guard, the live MCP wrapper records the generation and
size of the exact queue log, raw queue exit, ``steps.log`` and, when selected,
the primary runner ``suites/<run>/summary.json``. It reads each by its
generation-qualified URL, checks the byte count, and checks that those
generations are still live through collection. Raw bytes are saved alongside
``evidence.generations``, which lists qualified reads that passed the initial
generation and size checks. The run log records the final verdict. A separate
live-prefix sync collects diagnostics and excludes the step log and primary
summary. A historical generation cannot stand in for a changed live object.

The ordinary guest proves its local tree against the sender's full source pin.
It uses create-only uploads and records the qualified URLs returned by Cloud
SDK ``gcloud storage cp --print-created-message`` for ``steps.log`` and the
primary summary. The host requires exact matches to those references, so
identical bytes at a later generation fail. The generic queue publisher and
hidden guest supply no producer references. For their files the first observed
generation is the baseline, so the checks cover replacement from observation
through collection. The ordinary guest and host wrapper are deployed together
from the committed sender. The guest Cloud SDK must support
``--print-created-message`` with recursive conditional copies and emit
``Created: gs://…#<generation>`` for each evidence object. The release kit keeps
the Studio request-owner interface 4 contract and needs no new adapter.

Success requires a zero queue exit and the expected passing steps in the
digest-matched step log. With ``SUITES`` set, pass distinct, exact runner names
separated by spaces. The native suite step records the runner exit, the
freshly proven source revision, executable path, size and SHA-256, and the
primary summary's SHA-256. The host checks the collected bytes and requires a
passing row for every requested name, matching source and binary evidence, and
no requested skip. The ordinary smoke can omit ``SUITES``. The hidden proof
refuses nonempty ``SUITES``. A fetch failure, missing evidence or nonzero exit
is a command failure. Shutdown and
metadata restoration are reported separately. If the MCP wrapper cannot list
VM results during cleanup, it checks the same request under its retained
guards and attempts its own stop when no mutation is pending. An unresolved
start, stop or restoration retains the guards and recovery directory and
returns exit 3. Cleanup restores metadata only after confirming the VM is off.

Release qualification still needs the exact reviewed sender with the paired
kit adapter and a Windows PowerShell run. Verify startup metadata and the
queue fallback, redirected command logs and the raw exit object, exact
summary collection with the deployed Cloud SDK, and installer cleanup after
an interruption. Host fake-cloud checks cover sender decisions and evidence
validation without running PowerShell or Windows Installer.

Uploaded bench candidates use the full SHA-256 in the object path. An existing
candidate must have the expected bytes at a generation that stays live through
verification. New Windows freezes publish the app and its native receipt,
including the full MSI digest, in one directory rename. Reuse verifies the
digest, the expected install and candidate paths, the frozen executable and
the full inventory. Complete older freezes can still supply the full MSI
digest in ``MSI.json``. A legacy receipt with no MSI record requires a fresh
freeze from the verified installer after the operator retires the incomplete
candidate directory.

Use ``down --disposable INSTANCE_ID`` only to discard the dedicated VM
created by ``up`` and its dedicated resources. Confirm the numeric Compute
instance ID, that the machine has no sign-ins or state to keep, and that the
resources serve only this VM. The launcher can check workstation provisioning
provenance and the retention marker set for a bench dispatch. Manual guest
sign-ins require operator knowledge. The instance must be off and its request
released before approval is recorded. The canonical bucket holds a teardown
record with the approved identity, ancillary resource IDs and exact object
generations. After a confirmed partial teardown, repeat the same command with
the same project, zone, VM, bucket and instance ID. Reconcile any ambiguous
operation and retire only the verified guards first. Missing approved resources
are skipped, and a replacement resource or newer object generation has no
deletion authority from the old approval. A missing VM without an existing
teardown record cannot start a cleanup. The bucket containers remain available
for reuse.

Several machines
----------------

The steps of one plan can be spread over identical machines with
``ANGELO_BENCH_ONLY``, for example the gate steps and one model's
head-to-head on one machine, and each other model's head-to-head and
returning-user steps (``h2h-<model>-* returning-<model>-*``) on a machine of
its own. Two trials still never run at once on one machine. Run the gate
steps first and start the other machines only once every gate is at its bar:
a machine whose steps hold no gate cannot check it.

To make the other machines, stop the prepared machine after ``bench prep``
and an unbilled ``bench dry``, before any sign-in, and make a machine image of
it named ``<machine>-bench-base`` (``gcloud compute machine-images create``;
``ANGELO_GCP_IMAGE`` names another). It holds the tools, the MCP side and the
frozen candidate but no credential. Then, from the workstation::

   ANGELO_GCP_NAME=<machine> scripts/angelo/gcp_windows_validate.sh clone <clone>

Each clone gets its own bucket (``<project>-<clone>``: the command queue,
inputs and results never mix), readable by the original machine's service
account, which the image keeps; it boots once, finds nothing to do and powers
itself off. Then steps 1 to 5 with ``ANGELO_GCP_NAME=<clone>``. A sign-in is
never copied: each clone signs in itself.

Signing in
----------

While ``bench prep`` waits, from the workstation::

   gcloud compute reset-windows-password <machine> --user <operator> \
     --zone <zone> --project <project>
   gcloud compute start-iap-tunnel <machine> 3389 --local-host-port=localhost:13389 \
     --zone <zone> --project <project>

The first prints a password for a new local administrator ``<operator>`` to
you alone; keep it out of chats and files. Leave the tunnel running, connect
a Remote Desktop client to ``localhost:13389`` as ``<operator>`` with that
password, open PowerShell there and run::

   powershell -ExecutionPolicy Bypass -File C:\angelo\src\scripts\angelo\windows_final_runs.ps1 -SignIn

(add ``-Accounts chatgpt`` or ``-Accounts claude`` on a machine whose steps
use only one connection). It creates the bench's connections
(``final_runs.py prepare-connections``: one Claude and one ChatGPT
subscription, each with its own profile in ``C:\angelo\bench\connections``,
never the person's own) and then:

* **Claude Code** prints a sign-in URL: open it in a browser on the
  workstation (copy it across), sign in with the Claude subscription, and
  paste the code it shows back into the session.
* **Codex** prints a URL and a one-time code: open the URL in a browser
  signed in to the ChatGPT account the benchmark should use, and enter the
  code. If the page refuses device codes, allow them in ChatGPT's settings
  (Security) and run ``-SignIn`` again; finished sign-ins are kept.

It checks the sign-ins (``check-sign-in``) and writes
``SIGNED-IN`` with the accounts it checked; sign out of the session and stop
the tunnel, and the stage continues by itself. The sign-ins stay on that
machine, in Claude Code's and Codex's own files in the bench profiles
(Codex's kept in a file, not one Windows user's credential store); nothing
reads them, and none is ever copied to another machine. Angelo and the stock
Codex use the same ChatGPT profile, as on a workstation.

A kept sign-in is checked again at every later ``bench prep``, ``prepdry`` and
pre-boot, and not by its files alone: ``check-sign-in --claude <exe> --codex
<exe>`` runs each CLI's own unbilled check on its profile (Claude Code's
``auth status``, judged by the rule a chat starts by, and Codex's ``login
status``; ``final_runs_report.probe_sign_in``). A login that expired is no
sign-in: the check prints ``SIGN-IN EXPIRED on <machine>, <account>: <what the CLI
said>``, ``prepdry`` and the pre-boot refuse naming the machine, and ``prep``
waits for a new sign-in (two VMs' logins had expired on 2026-11-26 while their
files stayed, and every trial then failed in under a second).

Results
-------

Each session ends by copying its campaign (every step's results,
``JOURNAL.jsonl``, ``STATE.json`` and the session's ``report`` as
``REPORT.json``) to ``gs://<project>-<machine>/bench/campaign-msi-<sha12>/``
(``<sha12>``: the first 12 hexadecimal digits of the MSI's SHA-256; ``-<name>`` follows it for a named run,
`One campaign per run`_) and ``facts.json`` beside it. On the
workstation::

   gcloud storage rsync --recursive \
     gs://<project>-<machine>/bench/campaign-msi-<sha12> <results folder>/<machine>

and read each machine's ``REPORT.json``; the machines' folders together are
the campaign. Stop and resume as on a workstation (`Resume, stop and provider
limits`_): ``bench run`` again continues a machine's campaign where it
stopped.

Files
=====

All under ``tests/python/angelo_agent/``.

``final_runs.py``
   The driver (``freeze``, ``init``, ``plan``, ``dry-run``, ``headroom``,
   ``run``, ``status``, ``report``, ``check-sign-in``,
   ``prepare-connections``).
``final_runs_plan.py``
   The steps in run order, their commands' common options and their
   estimates.
``final_runs_load.py``
   The quiet-machine guard and the load sampler.
``final_runs_freeze.py``
   The candidate's freeze and its checks.
``final_runs_report.py``
   The report, the returning-user columns, the rate-limit read and the
   sign-in check.
``final_runs_mcp.py``
   Bundles the MCP side's frozen add-on and server with digests and a
   requirements file pinning every dependency, and installs the bundle on
   another machine, so both machines run byte-identical add-on and server
   code with version-identical dependencies.
``final_runs_sources.py``
   The one-shot tests' source pictures on another machine: the manifest is
   the tests' own SHA-256 pins; ``check`` and ``paths`` verify a folder
   against them (on the workstation before the upload, on the machine after
   the download).
``test_native_final_runs.py``
   Host tests, nothing launched: the order and commands, the gate bar,
   provider limits, the quiet-machine guard, resume and set-aside trials, the
   freeze, the MCP bundle and the refusals.
``test_native_windows_bench_stage.py`` and ``ps_stderr_lint.py``
   Host tests of the Windows stage's failure paths: ``wait-off`` against a
   stand-in ``gcloud`` (READY only for a live stage, the stage's exit code as
   the verdict, a kept sign-in), the kept-sign-in check, and a read of the
   VM's scripts (``windows_final_runs.ps1``, ``windows_bench_tools.ps1``,
   ``windows_cloud_bootstrap.ps1``) for a native call whose stderr is
   redirected while ``$ErrorActionPreference`` may be ``Stop``: Windows
   PowerShell 5.1 makes each such line an error record, and under Stop the
   first ends the script (gcloud's progress output on stderr would do so).
   Such calls run under ``Continue`` and check their exit code
   (``Invoke-Native``, ``Invoke-Gcloud``). Also what only the bench user's
   session shows at full dry-run depth: the stock Blender jobs' Windows
   profile folders and the MCP runtime's own interpreter.
``bench_totals.py``, ``list_prices.py``
   Totals that keep an unrecorded value unknown, each comparison's one cost
   basis, and list prices with the price step per request
   (``oneshot_metrics`` re-exports the latter).
``test_native_bench_unknown_totals.py``, ``test_native_bench_price_step.py``, ``test_native_bench_cost_basis.py``
   Host tests of them: unknown and partly recorded trials, sums of requests
   priced per request or refused, and one cost basis per comparison.
``test_native_final_runs_unknown_load.py``
   Host tests that an unreadable process list or load is never read as a
   quiet machine.
``bench_workdirs.py``, ``test_native_bench_workdirs.py``
   The runtimes' working folders, outside any checkout, and the refusal of a
   trial whose folder or client home would give it project context.
``test_native_bench_cache_ttl.py``
   Host tests of list prices by cache-write TTL: 1-hour, 5-minute, mixed,
   partial and missing splits, the split read from a recorded stream, and
   both sides of an embedded recorded Opus sample matching Claude Code's
   estimate.
   ``ANGELO_BENCH_RECORDED_RUN=<step folder>`` also checks every request of a
   recorded Claude head-to-head step.
