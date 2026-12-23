.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
.. SPDX-License-Identifier: GPL-2.0-or-later

##########################################
Headless Memory Cap and Background Queue
##########################################

Running multiple multi-million-triangle jobs concurrently under ``Angelo -b`` (``--background``)
can exceed host or container RAM (for example, two 5M-triangle retopology runs on a 16 GB machine)
and wedge the machine in swap thrashing. Angelo v3.0.0 adds both automatic safeguards and explicit
controls for headless ``-b`` runs and the ``angelo_server.py`` worker pool.

CLI Flags and Environment Variables (``Angelo -b``)
===================================================

====================================  ===================================  ================================================================================
Flag                                  Environment Variable                 Meaning
====================================  ===================================  ================================================================================
``--memory-limit <MB>``               ``ANGELO_MEMORY_LIMIT_MB``           Sampled physical/committed memory limit (MiB) for ``-b`` runs. Clamps
                                                                           ``U.memcachelimit`` / ``U.undomemory`` and runtime caches, requests
                                                                           cancellation on breach, and exits with code ``137`` (hard-exiting if usage
                                                                           keeps climbing; outputs may be incomplete on hard stop). Pass ``0`` to
                                                                           disable automatic memory guards.
``--background-queue <N>``            ``ANGELO_BACKGROUND_QUEUE``          Limit concurrent ``-b`` processes to ``N`` via cross-process OS file locks
                                                                           (``flock`` on POSIX, ``LockFileEx`` on Windows) acquired before loading scenes
                                                                           or running Python scripts. Pass ``1`` to serialize heavy batch jobs.
``--background-queue-timeout <sec>``  ``ANGELO_BACKGROUND_QUEUE_TIMEOUT``  Maximum seconds to wait for a ``--background-queue`` or automatic heavy-job
                                                                           slot (``0`` waits indefinitely).
``--background-queue-dir <path>``     ``ANGELO_BACKGROUND_QUEUE_DIR``      Directory storing queue lock files (defaults to ``$XDG_RUNTIME_DIR/angelo-bg-queue``
                                                                           on Linux when set, else a user-owned ``0700`` directory under ``TMPDIR`` / temp).
====================================  ===================================  ================================================================================

Invalid values for these flags or environment variables fail startup immediately rather than
running uncapped. Passing these flags without ``-b`` / ``--background`` emits a warning.

Automatic Protections in ``-b`` Mode
====================================

Even when no flags are passed:

* **Heavy-job auto-serialization**: In ``-b`` mode, ``object.retopology`` and
  ``object.voxel_remesh`` estimate peak memory before running. Jobs whose projected footprint
  exceeds ``--memory-limit`` or machine/container RAM minus reserve are refused cleanly before
  allocating. Jobs whose estimated peak exceeds 35% of physical/container RAM automatically
  serialize across processes via the cross-process ``heavy-0.lock`` slot unless a single-slot
  ``--background-queue 1`` is already held.
* **Anti-hang memory watchdog**: A lightweight 250 ms watchdog thread monitors process memory
  (macOS ``phys_footprint``, Linux ``VmRSS + VmSwap``, Windows ``PrivateUsage``) against container-
  and host-aware physical/available memory (Linux cgroup v2 ``memory.max`` and cgroup v1 limits are
  respected). If this process holds >= 20% of physical/container RAM while available memory stays
  below ``max(512 MiB, 5% physical)`` for 750 ms (or drops under 1%), it requests cancellation and
  exits with code ``137`` (hard-stopping if memory does not recover).
* **Interruptible headless retopology**: ``object.retopology`` honours ``G.is_break`` during
  blocking ``-b`` Python runs so Ctrl+C and memory-limit aborts stop cleanly mid-solve.

Headless HTTP Server (``angelo_server.py``)
===========================================

``ServerWorkerPool``, ``HeadlessSessionManager``, and ``scripts/angelo/angelo_server.py`` (see
:doc:`headless_server` for full deployment, API, Desktop offload, and remote MCP usage) add two
additional memory controls:

* ``--max-total-rss-mb <MB>`` (``ANGELO_SERVER_MAX_TOTAL_RSS_MB``): Atomically queues additional
  concurrent stateless jobs whenever at least one worker is busy or starting and combined live
  worker RSS reaches the budget. Reported in ``/health`` via ``max_total_rss_mb`` and
  ``jobs_queued_for_memory``.
* ``--hard-worker-rss-mb <MB>`` (``ANGELO_SERVER_HARD_WORKER_RSS_MB``): Passes
  ``--memory-limit <MB>`` to both stateless pool workers and stateful session workers and runs an
  in-flight RSS watchdog during ``call()``, terminating runaway workers mid-job and returning HTTP
  ``507`` (``MEMORY_LIMIT_EXCEEDED`` with ``recovery_hint``) on synchronous and session endpoints
  and storing ``error_code: "MEMORY_LIMIT_EXCEEDED"`` on async ``/v1/jobs/{id}`` records.
