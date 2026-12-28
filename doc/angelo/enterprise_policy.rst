.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
..
.. SPDX-License-Identifier: GPL-2.0-or-later

Angelo for organizations: managed policy and team sign-in
**********************************************************

For IT administrators who deploy Angelo to an organization's computers. The
policy is read by ``managed_policy.py`` and combined with the organization's by
``managed_organization.py`` (with the modules named below); the people-facing side of team sign-in is in ``ai_providers.rst``, "Team account
and team connections".

What an organization can control
================================

Angelo reads a **machine policy** once at startup. Nobody can change it from
inside the app: the settings it sets are locked and shown as "managed by your
organization" in Preferences > AI Providers. Every key is optional; an unset
key keeps Angelo's default.

===================================  =============  =======  ============================================================
Key                                  Type           Default  Effect
===================================  =============  =======  ============================================================
``ConsoleURL``                       string (URL)   —        The Angelo console to sign in to, ``https://`` origin only.
                                                             Wins over ``ANGELO_CONSOLE_URL``.
``GatewayURL``                       string (URL)   —        The Angelo gateway for team connections, ``https://`` origin
                                                             only. Wins over ``ANGELO_GATEWAY_URL``.
``RequireTeamSignIn``                boolean        false    No AI connection can be used until the person is signed in
                                                             to the organization's Angelo team. Personal connections (if
                                                             allowed) appear only after that sign-in.
``Organization``                     string (UUID)  —        The organization a sign-in must be for. A sign-in to any
                                                             other organization is revoked at once.
``EmailDomains``                     string list    —        The sign-in's email must be at one of these domains (for
                                                             example ``northwind.example``); otherwise it is revoked at
                                                             once.
``AllowPersonalConnections``         boolean        true     false: only team connections. People can't add or use
                                                             subscriptions (ChatGPT, Claude), their own API keys or their
                                                             own model servers (``ai_providers.rst``, "Personal model
                                                             servers"); the ones already saved stay on the computer,
                                                             unused, and what runs on them ends.
``AllowPersonalMediaConnections``    boolean        true     false: Media Studio and Generation Flows allow only your
                                                             organization's team keys (Scenario, BytePlus, fal, Magnific,
                                                             Higgsfield, Kling AI, Alibaba Model Studio, Tripo, Meshy, OpenAI and
                                                             Gemini) while personal coding connections remain unaffected.
``AllowLocalCLIAccess``              boolean        true     false: the local ``angelo`` command-line access for coding
                                                             agents on the computer stays closed and its preference is
                                                             locked (``external_cli.rst``). It is the connection AI apps
                                                             use too, so it closes them all.
``AllowExternalApps``                boolean        true     false: no AI app connected over Angelo's MCP (Claude Code,
                                                             Codex, Cursor and others) can use Angelo; apps already
                                                             connected stop ("External AI apps" below says
                                                             when).
``ExternalApps``                     string list    —        Only these apps may: ``claude_code``, ``codex``,
                                                             ``deepseek_harness``, ``qwen_code``, ``minimax_code``,
                                                             ``kimi_code``, ``claude_desktop``, ``cursor``, ``vscode``,
                                                             ``other`` (any other MCP client). The setup row the person
                                                             connected the app from, not a verified program ("External
                                                             AI apps").
``PreapprovedExternalApps``          string list    —        **Machine-wide OS admin policy only** (macOS device MDM
                                                             plist, Windows ``HKLM``, Linux ``/etc/angelo/policy.json``;
                                                             per-user plists, ``HKCU``, and ``ANGELO_POLICY_FILE`` are
                                                             ignored). External app kinds authorized for unattended
                                                             registration via ``angelo_mcp.py --auto-connect``. Capped
                                                             at ``ASK`` or ``READ_ONLY`` (never ``AUTO_BOUNDED``), still
                                                             subject to ``AllowLocalCLIAccess``, ``AllowExternalApps``,
                                                             ``ExternalApps``, ``AllowExternalAppSteering``, and
                                                             ``RequireAskForEdits``; any unusable value fails closed
                                                             (admits no apps).
``AllowExternalAppSteering``         boolean        true     false: apps may only look (their conversation, the scene,
                                                             views, the window, state, usage) and press Stop; they can't
                                                             give Angelo's agent work.
``AllowAddOnServers``                boolean        true     false: only Angelo's own servers accept connections in
                                                             Angelo, so add-ons can't open a server for other
                                                             programs, as Blender MCP add-ons do. Add-ons that connect
                                                             out, use UDP or a helper program are not stopped ("Add-ons
                                                             that accept connections" below).
``AllowVoice``                       boolean        true     false: voice chat is off.
``AllowAutoApproval``                boolean        true     false: the session-only trusted-script consent and the
                                                             person's Always allow scripts (automatic approval of agent
                                                             scripts) can't be given or used, and queued automatic
                                                             scripts are blocked at once. Edits are not affected (see
                                                             ``RequireAskForEdits``). Neither value replaces manual
                                                             review of the exact code or overrides Read Only.
``RequireAskForEdits``               boolean        false    true: every chat uses Ask before changes. Auto bounded
                                                             edits (otherwise a new chat's default) reads as Ask and
                                                             can't be chosen ("Turned off by your organization."), so
                                                             queued edits ask too. It still allows "Trust scripts for
                                                             this chat": add ``AllowAutoApproval`` false to have every
                                                             script reviewed too.
``AllowCollaborators``               boolean        true     false: the agent can't consult another connection's model.
``AdminContact``                     string         —        Shown after "Contact your admin for access:" (an email
                                                             address, a URL or a help-desk name, at most 200 characters).
``ExtraCACertificates``              string (path)  —        An absolute path to a PEM file of extra trusted root
                                                             certificates, for networks that inspect TLS. Added to
                                                             Angelo's own roots, never a replacement; Claude Code
                                                             receives it as ``NODE_EXTRA_CA_CERTS`` and Codex as
                                                             ``CODEX_CA_CERTIFICATE``.
``CustomEndpoints``                  list or JSON   —        Your organization's own model servers (LiteLLM, Portkey,
                                     text                    OpenRouter, Azure OpenAI, vLLM, Ollama, LM Studio or an
                                                             in-house proxy) for the coding agents, in the console's
                                                             ``customEndpoints`` form (``ai_providers.rst``, "Custom
                                                             model endpoints"): an array in a configuration profile,
                                                             or its JSON text in a registry string. Set, it wins over
                                                             the console's, even empty, and is shown locked. Each
                                                             member still needs a team seat and adds their own key:
                                                             an organization's secrets never reach the app, so no
                                                             key is ever in the policy or the console's answer.
                                                             Only the policy may name a key program
                                                             (``"credential": "command"``) for short-lived keys.
                                                             Requires ``Organization``: the servers run only for
                                                             that organization's signed-in members (their seats,
                                                             their usage). Without a usable ``Organization`` they
                                                             are off and the key is reported as a problem.
``DisableUpdateCheck``               boolean        false    true: Angelo never asks whether a newer version exists,
                                                             not even from Check for Updates…, so it never downloads or
                                                             installs one either; the setting is shown locked. An
                                                             install for all users (the MSI with ``ALLUSERS=1``, an app
                                                             in a folder people can't write) never installs updates
                                                             itself; it only tells.
``UpdateFeedURL``                    string (URL)   —        An https address (no user name, query or other port) of
                                                             your own copy of Angelo's signed update file,
                                                             ``stable.json``. The signature is still required.
                                                             Installers then download from the same paths
                                                             beside it (``updates_and_reports.rst``).
``DisableCrashReporting``            boolean        false    true: no crash dialog, report or upload; the crash log
                                                             stays in the temporary folder.
``DeniedReadFolders``                string list    —        Folders or glob patterns (absolute or ``~``-relative) that
                                                             Angelo's agent scripts, file tools, context folders and chat
                                                             attachments may not read (``policy_deny_read.py``). Multiple
                                                             managed sources union (strictly narrowing). An unusable entry
                                                             still enforces every valid entry and stops agent chats until
                                                             fixed. Angelo also enforces Codex and Claude Code deny-read
                                                             rules on macOS, Windows and Linux (:doc:`script_confinement`).
===================================  =============  =======  ============================================================

**Unusable values are never ignored.** A value of the wrong type or form is
applied in the restrictive direction and reported to the person in AI
Providers ("Your organization's Angelo policy has unusable values (…)"): an
``Allow…`` switch reads as off, ``RequireTeamSignIn`` and the ``Disable…``
switches as on, an unusable ``ConsoleURL``, ``GatewayURL``, ``Organization`` or
``EmailDomains`` turns team sign-in off rather than falling back to Angelo's
defaults, and an unusable ``UpdateFeedURL`` stops the update check rather than
falling back to Angelo's own address. An unusable ``CustomEndpoints`` entry is
left out whole (the others still apply) and reported, and so is an unknown
``ExternalApps`` id (the known ones still apply; a value that is no list allows
no app, never any). ``ExternalApps`` is a list (a plist array, ``REG_MULTI_SZ``,
a JSON array) or one text of ids separated by commas or spaces, matched without
case; an empty list allows no app. Booleans accept
true/false, 1/0 and yes/no (any case); a missing ``ExtraCACertificates`` file
adds nothing. Unknown keys are ignored.

Where the policy comes from
===========================

Sources, highest precedence first; a key set by an earlier source wins over
the same key in a later one, except the switches (``Allow…``, ``Require…``,
``Disable…``) and ``ExternalApps``, which every source can only narrow: when
several managed sources set one, the strictest applies (a switch any of them
turns off stays off; the app list is the apps all of them allow):

1. **macOS**: managed preferences for the domain ``studio.hyperbond.angelo`` (the app's
   bundle identifier), delivered by a configuration profile from your device
   management service. A device-level profile
   (``/Library/Managed Preferences/studio.hyperbond.angelo.plist``) wins over a
   user-level one (``/Library/Managed Preferences/<user>/studio.hyperbond.angelo.plist``).
   Known limit (since 2.1.0; coordinator ruling, 2026-12-01): when macOS can't resolve the logged-in user's account
   name, the user-level profile can't be located and is read as absent, so a restriction set only there doesn't apply
   until the account resolves again; put restrictions in the device-level profile to avoid it. A Gemini subscription
   refuses in that case. Planned for 2.3.0: an unresolved account keeps the last policy read and closes local CLI
   access until it resolves.
2. **Windows**: registry values under
   ``HKEY_LOCAL_MACHINE\SOFTWARE\Policies\Hyperbond\Angelo`` (the 64-bit view),
   then the same key under ``HKEY_CURRENT_USER``.
3. **Linux**: ``/etc/angelo/policy.json``, a JSON object of the keys above.
4. ``ANGELO_POLICY_FILE``, a JSON file named by an environment variable, for
   trying a policy out without device management. Whoever starts Angelo names
   this file (a script or a coding agent's shell included), so it can only
   narrow access, and only through keys no managed source sets:

   * An ``Allow…`` switch it turns off, and a ``Require…`` or ``Disable…`` switch
     it turns on, apply. An unusable switch value applies restrictively, as from
     a managed source, so a typo can't widen access here either.
   * Every key that would grant, redirect or name anything is left out:
     ``ExtraCACertificates``, ``CustomEndpoints`` (an empty list too),
     ``ConsoleURL``, ``GatewayURL``, ``UpdateFeedURL``, ``Organization``,
     ``EmailDomains``, ``ExternalApps``, ``PreapprovedExternalApps``, ``DeniedReadFolders`` and ``AdminContact``. Deliver those through one of the
     managed sources above.
   * What it left out, and what was unusable in it, are said as the file's own
     (never as the organization's), on AI Providers and in Preferences' Angelo
     team section, whether or not a managed policy exists. A key a managed
     source already sets is not reported.

   Known and accepted (security audit 2026-11-01, L7): where no managed source
   sets them, the environment variables ``ANGELO_CONSOLE_URL``,
   ``ANGELO_GATEWAY_URL`` and ``ANGELO_UPDATE_FEED_URL`` still point Angelo at
   another console, gateway or (signed) update feed, and ``NODE_EXTRA_CA_CERTS``
   and ``SSL_CERT_FILE`` reach the coding agents. Pin ``ConsoleURL``,
   ``GatewayURL`` and ``UpdateFeedURL`` in a managed source where that matters.

macOS configuration profile
---------------------------

Deliver a *Custom Settings* (Application & Custom Settings) payload for the
preference domain ``studio.hyperbond.angelo``, for example::

    <?xml version="1.0" encoding="UTF-8"?>
    <!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
    <plist version="1.0">
    <dict>
      <key>PayloadContent</key>
      <array>
        <dict>
          <key>PayloadType</key><string>studio.hyperbond.angelo</string>
          <key>PayloadIdentifier</key><string>example.angelo.policy</string>
          <key>PayloadUUID</key><string>REPLACE-WITH-A-UUID</string>
          <key>PayloadVersion</key><integer>1</integer>
          <key>RequireTeamSignIn</key><true/>
          <key>AllowPersonalConnections</key><false/>
          <key>Organization</key><string>REPLACE-WITH-YOUR-ORGANIZATION-ID</string>
          <key>EmailDomains</key><array><string>northwind.example</string></array>
          <key>AdminContact</key><string>it-help@northwind.example</string>
        </dict>
      </array>
      <key>PayloadDisplayName</key><string>Angelo policy</string>
      <key>PayloadIdentifier</key><string>example.angelo</string>
      <key>PayloadType</key><string>Configuration</string>
      <key>PayloadUUID</key><string>REPLACE-WITH-ANOTHER-UUID</string>
      <key>PayloadVersion</key><integer>1</integer>
    </dict>
    </plist>

Check what a computer received with
``defaults read "/Library/Managed Preferences/studio.hyperbond.angelo"``. The
organization's ID is shown in the console's organization settings and in its
URLs (``/orgs/<id>/…``).

Windows registry and Group Policy
---------------------------------

Booleans are ``REG_DWORD`` (1 or 0), text is ``REG_SZ`` (or ``REG_EXPAND_SZ``,
see below), and ``EmailDomains`` is ``REG_MULTI_SZ`` (or a comma-separated ``REG_SZ``), and
``DeniedReadFolders`` is ``REG_MULTI_SZ`` (or a single path or JSON array in
``REG_SZ`` / ``REG_EXPAND_SZ``). In a ``REG_EXPAND_SZ`` value, a variable such as ``%ProgramData%``
expands only from what ``HKEY_LOCAL_MACHINE`` records: the machine environment
(``SYSTEM\CurrentControlSet\Control\Session Manager\Environment``) and the
system folders (``SystemRoot``, ``windir``, ``SystemDrive``, ``ProgramData``,
``ALLUSERSPROFILE``, ``PUBLIC``, ``ProgramFiles``, ``ProgramFiles(x86)``,
``ProgramW6432``, ``CommonProgramFiles``), never from the environment Angelo was
started with, which whoever starts it sets. Any other name (``%USERPROFILE%``
included) stays as written, as Windows leaves an unknown name, so a path naming
one is unusable: applied restrictively and reported.
Deploy them with Group
Policy Preferences (Registry items), Intune, or any tool that writes the
policy key. An example ``.reg`` file::

    Windows Registry Editor Version 5.00

    [HKEY_LOCAL_MACHINE\SOFTWARE\Policies\Hyperbond\Angelo]
    "RequireTeamSignIn"=dword:00000001
    "AllowPersonalConnections"=dword:00000000
    "Organization"="REPLACE-WITH-YOUR-ORGANIZATION-ID"
    "AdminContact"="it-help@northwind.example"

ADMX administrative templates are not shipped yet.

Linux
-----

``/etc/angelo/policy.json``, readable by everyone and writable only by root::

    {"RequireTeamSignIn": true, "AllowPersonalConnections": false,
     "EmailDomains": ["northwind.example"], "AdminContact": "it-help@northwind.example"}

External AI apps
================

An AI app on the computer (Claude Code, Codex, Claude Desktop, Cursor, VS Code or
any other MCP client) works with Angelo only through Angelo's own agent, in its
own conversation, under the person's approvals (``external_mcp.rst``). Three keys
decide what an organization lets apps do, on top of ``AllowLocalCLIAccess`` (the
local connection itself):

* ``AllowExternalApps`` false: no app may use Angelo at all.
* ``ExternalApps``: only the listed apps may. **It names the setup row the person
  connected the app from** in Preferences > AI Providers > External AI apps (the
  app kind Angelo records with the app's key), **not a verified program**. An app
  runs as the person, under the same user account, so the person can paste one
  row's setup into another program; Angelo can't tell the difference. The key
  controls which apps people are offered and attributes every conversation, and it
  keeps a person from connecting an app the organization hasn't chosen by mistake;
  it is not a defence against a person working around it on their own computer.
* ``AllowExternalAppSteering`` false: apps may only look. They read their
  conversation, the scene observation, viewport pictures and views, the window,
  the state and usage, read the conversation's settings, and press Stop. Sending
  a task, changing the model, effort or approval mode, starting a fresh
  conversation and working on a file without Angelo's window are refused.
  Declining a card a hidden Angelo relays only stops work, as Stop does, and
  stays allowed.
* ``PreapprovedExternalApps`` (machine-wide OS admin policy only): allows IT
  administrators to pre-approve specific app kinds for unattended CLI
  registration (``angelo_mcp.py --auto-connect --app <app>``) on managed
  workstations. Only root/admin-writable machine sources apply (macOS
  ``/Library/Managed Preferences/studio.hyperbond.angelo.plist``, Windows
  ``HKEY_LOCAL_MACHINE\SOFTWARE\Policies\Hyperbond\Angelo``, and Linux
  ``/etc/angelo/policy.json``); per-user macOS plists, Windows
  ``HKEY_CURRENT_USER``, and ``ANGELO_POLICY_FILE`` cannot pre-approve apps.
  Unattended connect still caps new registrations at ``ASK`` or ``READ_ONLY``
  (clamped to ``READ_ONLY`` when ``AllowExternalAppSteering`` is false),
  refuses to hijack a label belonging to another app kind, never weakens an
  existing stricter approval floor or clears ``goal_ended``, reports live
  listener status (``listening`` / ``listening_reason``), and logs every
  attempt to ``<state>/mcp/pairing_audit.jsonl`` (``external_mcp.rst``).

How they apply:

* **Every app command is checked** where Angelo already authorizes it again on its
  main thread, so the check reads three values of a policy kept in memory and costs
  nothing measurable per request ("Cost" below).
* **What the app is told.** A refused tool answers ``isError`` with ``code``
  ``organization_policy`` and ``message``, in English, ending in "Contact your
  admin for access" and ``AdminContact`` when set. For example: *Your organization
  doesn't allow Cursor to connect to Angelo.* Everything in a tool's answer reaches
  the app's model, so nothing in it is translated; the person reads the reason in
  their language in Angelo (the External AI apps card, the conversation's notice).
* **When a change applies.** A changed machine policy applies at Angelo's next
  launch. A change in the console reaches a running Angelo with its next sign-in
  renewal, within about 10 minutes; a computer that is offline keeps the policy it
  last received. On the first tick after a change arrives, an app it now refuses
  loses its work in Angelo as on a Disconnect: a running turn stops as the
  person's Stop does, a held goal ends, messages it left waiting are not sent (even
  after the conversation is loaded again), and its conversation says why. Its
  waiting reads and queued commands are answered with the reason. When only
  steering is taken away, the same happens to its work, and its reads go on; an
  app that may only look never starts a conversation by looking. Allowing it again
  lets its next message work.
* **What people see.** Preferences > AI Providers > External AI apps locks what the
  policy refuses: with ``AllowExternalApps`` false, the access switch (as with
  ``AllowLocalCLIAccess``); an app outside ``ExternalApps`` keeps only Disconnect and
  says *Your organization doesn't allow <app> to connect to Angelo.*; with steering
  off, the card says apps may only look. The page's "managed by your organization"
  notice lists External AI apps among the locked settings. Before a required team
  sign-in (no organization policy known yet), what is locked only for that reason
  says *Your organization requires signing in to its Angelo team first.* instead,
  on the card, on the add-on row, in the apps' refusals and wherever voice, Always
  allow scripts or personal connections are locked, because signing in, not the
  administrator, is what decides it.
* **Without Angelo's window**, ``angelo_open_file`` is refused with the reason
  before a hidden Angelo starts, from this computer's policy and the organization's
  policy the window kept from its last sign-in. Inside a hidden Angelo every
  command of the app goes through the same check as in the window, and an app the
  policy refuses outright can only close it. The kept copy is a file in the
  person's own folder, which a program running as them (an AI app with a shell
  among them) can change: only this computer's policy holds regardless of it. It
  decides only until a sign-in is restored: before a hidden start, in the window
  while its sign-in restores or the computer is offline, and at startup until the
  first check. The signed-in policy itself reaches every Angelo process through the
  shared sign-in record in the OS credential store, the window included: it adopts
  a newer record at its next sign-in renewal. On macOS a record another program
  rewrites can't be read until the person approves Angelo in a Keychain prompt. On
  Windows (Credential Manager) and Linux (Secret Service) any program running as
  the person can rewrite it, and every Angelo process, the window included, then
  follows the rewritten policy; there only this computer's policy holds against a
  program written to get round it. A console-signed policy that every process
  verifies is planned for 2.3.0.

Add-ons that accept connections
-------------------------------

Blender MCP add-ons (Blender Lab's MCP add-on, the BlenderMCP add-on on port 9876)
open a network socket inside Blender and run the Python another program sends.
Inside Angelo that code runs past Angelo's approvals, Undo, script confinement and
this policy. ``AllowAddOnServers`` false refuses the class rather than a list of
add-ons: **only Angelo's own servers can accept connections in Angelo.** Every
other socket that would accept connections (TCP, or a local Unix-domain socket)
is refused when it starts listening, whoever opens it: an add-on, an extension in
any repository (the System one included; Angelo ships none there), a package
installed into Angelo's Python, a startup script or the Text editor, on Blender's
main thread, a background thread or an event loop, through Python's ``socket``
module (``socketserver``, ``http.server``, ``asyncio``) or a library that listens
in its own native code (ZeroMQ and so Jupyter kernels, gRPC, ``uvloop``, which
uvicorn and the MCP SDK's HTTP transports use). Angelo judges every ``listen()``
in its process: Python's guard first, and the executable itself for the libraries
(it is in place before any of them loads). On Windows a named pipe created for
anyone but Angelo's own CLI and workers is refused too (``multiprocessing``'s
``AF_PIPE`` listener, ``asyncio``'s ``start_serving_pipe``,
``_winapi.CreateNamedPipe``, or ``CreateNamedPipeW`` looked up by name through
``ctypes``): the caller is the first code above Python's standard library and
installed packages. The standard library's private pipe pairs are not servers and
keep working, as ``socket.socketpair`` does: ``multiprocessing``'s ``Pipe`` (and so
its queues, pools and ``ProcessPoolExecutor``) and ``asyncio``'s subprocess pipes
make both ends of a one-instance pipe at once, which no other program can reach.
A refusal Python's own guard makes raises ``PermissionError`` with
*Your organization doesn't allow add-ons to accept connections in Angelo, so this
add-on's server can't start.* (before a required team sign-in, that it can only
once the person is signed in), in the person's language, which add-ons show when
their server fails to start; a library refused in its own native code gets the
operating system's "permission denied" instead, and Angelo's notice says why.

* **Angelo's notice.** Add-ons often report that failure as a bare line, so Angelo
  also says it in a corner card over the 3D view (``addon_server_notice``): which
  add-on (the first enabled add-on whose code tried to listen, else "An add-on"),
  that the organization's policy stopped it, whom to ask, and **Show Policy**, which
  opens AI Providers at the External AI apps card. A layout change that takes its
  3D view (Manual to Director, for example) does not lose it: it shows again once
  the new layout has settled, until the person closes it.
* **Unaffected:** outgoing connections, also from a chosen local address
  (downloads, asset stores, licence checks), UDP receivers (motion capture, OSC),
  ``socket.socketpair`` and, on Windows, the standard library's private pipe pairs
  (``multiprocessing`` queues and pools, ``ProcessPoolExecutor``, ``asyncio``
  subprocess pipes, Blender's remote asset downloads) and Angelo's own local servers (its sign-in page, web previews, the engine link
  and the local connection AI apps use).
* **Not stopped, by design:** an add-on that connects out to a server of its own,
  receives over UDP, or runs a helper program that listens. These are other
  architectures, not ways round the check; to control them, control which add-ons
  people can install.
* **Not seen by the native check:** a library that makes the operating system's
  call itself instead of calling ``listen()``, one that looks ``listen`` up while
  it runs (``dlsym``, ``GetProcAddress``), on Windows one that delay-loads Winsock
  or creates a named pipe in its own native code, and on macOS a listen made inside
  a system framework (CFSocket, Network.framework), whose images in the shared
  cache Angelo doesn't rebind. Ordinary add-on libraries do none of these.
* **Through Python's** ``ctypes``: a lookup of ``listen`` or of Windows' pipe server
  (``CreateNamedPipeW``, ``CreateNamedPipeA``) by name is refused. Angelo's Python
  (3.13) audits no ``ctypes`` call, so Python's guard does not see a call through a
  function pointer (one looked up before the policy took effect, by ordinal such as
  ``ws2_32[13]``, or with ``GetProcAddress``): the native check still stops such a
  ``listen`` where it interposes, as above, and Windows' pipe server reached that
  way (kernelbase's, say) is not judged. Not seen either: a raw system call,
  ntdll's ``NtCreateNamedPipeFile``, and an RPC server rpcrt4 starts
  (``RpcServerUseProtseqEp`` with ``ncacn_np`` or ``ncalrpc``, then
  ``RpcServerListen``), whose pipe or port is made in native code.
* **Also stopped:** an add-on that receives from a local program over TCP for
  another purpose (an asset store's "send to Blender" listener, for example). There
  is no exception list: the maintainer chose one switch for 2.2.0.
* **When.** It is in force before any of the person's startup scripts or add-ons
  run, in the window and in ``Angelo --background`` runs (a ``--command`` an
  extension adds included), from this computer's policy and the organization's
  policy the window saved from its last sign-in. That saved copy is a file in the
  person's own folder: only this computer's policy holds regardless of it. When this
  computer's policy requires the team sign-in (``RequireTeamSignIn``, or
  ``AllowPersonalConnections`` false) and no organization policy is known yet (no
  saved copy, an unreadable one, or one from another console), add-on servers stay
  refused until the signed-in organization's policy allows them, as everything the
  organization could refuse is (see "The organization's own policy"); until then
  the refusal and Angelo's notice say to sign in to the organization's Angelo team
  rather than that the organization refused. The saved copy is read
  as the window reads it: the newer of the file and a save still owed. If the
  policy can't be read at all at startup, add-on servers are refused until the
  window's first check. In the window, a change in the console applies
  when Angelo next renews its sign-in (within about 10 minutes); a server an add-on
  opened before the policy arrived keeps running until Angelo restarts.
* **Not a sandbox.** Code the person installed runs as them. This stops ordinary
  add-on servers, not an add-on written to get round it, which can in a few lines
  (native code that makes the system call itself, a helper program, or changing
  Angelo's own modules or state, or Python's standard library: ``multiprocessing``
  and ``_winapi`` so a private pipe pair is left a server, of which Angelo notices
  the pair's module or ``_winapi`` functions being replaced, not every change) as
  on any computer.
* **Cost.** Nothing while the key is unset: the check (Python's
  ``socket.socket.listen`` replaced, and an audit hook on ``socket.bind`` for
  sockets that listen another way and on ``ctypes`` lookups) is installed the
  first time the policy needs it. The native check is in place from start-up and
  costs one memory read per ``listen()`` while nothing is refused. Installed, the
  hook returns after a comparison and a set lookup for every other event; a listen
  costs one more check ("Cost" below). An ordinary ``ctypes`` call raises no event
  on Angelo's Python, so Python's check adds nothing to it. On Windows that first install also imports
  ``multiprocessing.connection`` and ``asyncio.windows_utils`` (and with it
  ``asyncio``) to know the private pipe pairs, once per process and only when the
  policy refuses add-on servers. While refused, each of Angelo's ticks looks
  the refusal up once in the interface language, because Blender translates on its
  main thread only and add-on servers usually start on another one.

Cost
----

Measured on Mac 1 (M4 Pro, 2026-11-27, in a queued slot), Python 3.13:

* ``bench_app_policy.py`` (medians of 7 repeats of 20,000 calls): the check every
  app command now makes (``app_policy.refusal`` on the tick's policy) takes
  0.34 µs; reading the effective policy with a signed-in organization's policy
  takes 0.16 µs, kept while neither policy changes (built on every call it took
  6.9 µs, as before this change). Deciding whether a settings change asks for
  steering takes 0.19 µs and the revocation check on a connected app 0.28 µs.
  The add-on hook, once installed, adds 85 ns to each audited event
  (``sys.audit`` 26 → 111 ns, fresh interpreters interleaved; 72 ns in the
  previous day's slot); an unmanaged Angelo has no hook.
* Windows (a build VM, Angelo's Python 3.13, three fresh interpreters each): the
  first time the policy refuses add-on servers, installing the check took 58.4,
  55.4 and 54.7 ms, once per process. An ordinary ``ctypes`` call is not judged on
  Python 3.13 (it raises no audit event), so Python's check adds nothing to it.
* ``bench_external_mcp_latency.py --rounds 30``, the three builds interleaved
  twice (an MCP client through the launcher to the window, p50 / p75 ms, the two
  runs' range): published 2.1.0 read 19.9 / 20.0, scene 23.7–23.8 /
  23.9–24.1, viewport 17.4 / 17.6; this change unmanaged 20.0 / 20.0–20.1,
  23.6–23.7 / 23.7–24.0, 17.2–17.4 / 17.6–18.0; with a policy (add-on hook
  armed) 20.0 / 20.1, 23.7–23.8 / 23.9, 17.4 / 17.7–17.8. No difference beyond
  the run-to-run spread.

What people see
===============

* **The status bar**, right of the version number, shows the signed-in team
  and person (a warning icon when they have no seat) or **Sign in**; its menu
  has the account, seat, usage this period, the console pages (Profile and
  Usage, Your Devices, Team Library), AI Providers and Sign Out.
* **Preferences > AI Providers** says which settings are managed and lists the
  team's connections. With ``AllowPersonalConnections`` off it shows only the
  team section.
* **No access.** Whenever someone signed in to a team, or on a managed
  computer, can't use AI (no seat, the team has added no provider keys, a
  removed membership, a sign-in for the wrong organization), the message ends
  in **Contact your admin for access**, followed by ``AdminContact`` when set.
  The chat's setup line says the same.

Sign-in, SSO and devices
========================

People sign in from Angelo, which opens their default browser at the console
(``https://console.angelo.studio/oauth/authorize``). The console handles the
sign-in itself: its own sign-in, email code, Google, GitHub, or your
organization's single sign-on when its email domain uses SSO. Angelo never
sees a password. On the allow screen the person picks the organization (one
per sign-in on a computer) and clicks Allow; the browser then returns to
Angelo on ``http://127.0.0.1:<random port>/callback`` on the same computer.

* **Seats.** Without a seat a person can sign in (the team library works) but
  can't use the team's AI connections.
* **Your devices.** Every sign-in is a device in the console (*Your devices*
  for the person, *People > Devices* for admins). Signing a device out, or
  removing the person from the organization, ends that computer's sign-in: at
  once for the console, within 10 minutes for the gateway's access tokens and
  within about a minute for the coding agents' keys. Angelo then says the
  computer was signed out (or that the person is no longer a member) and asks
  them to sign in again.
* **Sign out** in Angelo revokes the device on the console and removes its
  credentials from the computer.

Network
=======

Angelo needs the loopback address 127.0.0.1 on the computer itself during
sign-in (a local firewall must not block loopback connections) and outbound
HTTPS (port 443) to these hosts, or the origins your policy pins. A network
that allows only this list works for a team:

==========================================  ====================================================
Host                                        What for
==========================================  ====================================================
``gateway.angelo.studio``                   The team's AI traffic: model calls, generation
                                            submit and status, WebFetch pages
``console.angelo.studio``                   Sign-in, team reads, usage reports, the team
                                            library, crash reports
``angelo.studio``                           The update check (or your ``UpdateFeedURL`` mirror)
``downloads.angelo.studio``                 Installers, update deltas, motion models and
                                            optional base meshes (or the mirror)
``assets.toonlab.io``, ``cdn.toonlab.io``   The Angelo Library
Angelo's R2 storage host                    Team library files and re-hosted generation
(``*.r2.cloudflarestorage.com``)            results, by short-lived signed links
==========================================  ====================================================

Large files never pass through the gateway: they download directly from these
hosts. Generation results are the one exception to the list. By default they
download from the provider's own servers (Tripo, Meshy, fal, BytePlus), whose
hosts change and multiply. An organization whose network allows only the list
turns on re-hosting in the console: the gateway then copies each result into
Angelo's storage once and hands Angelo a signed link there, at the cost of a
few seconds per result (``docs/console/gateway.md`` in angelo-cloud,
"Re-hosted results").

Personal connections, when allowed, also reach their providers directly. While
the policy refuses personal connections, a saved personal key is not even
checked against its provider.

Whether personal connections may be used now is one rule,
``connection_access.personal_refusal_now`` (``personal_allowed``): off by
``AllowPersonalConnections``, or not yet under ``RequireTeamSignIn`` until the
team sign-in is made (offline, restoring or signing in is not signed in). The
chat's welcome and its connect options, AI Providers' rows, New connection,
invite sentence and offline line all ask it, never ``Policy.team_only``, which
stays true after a required sign-in succeeds. While the team is offline the
team section says what happens meanwhile: "Personal connections keep working"
only where the rule allows them; under a required sign-in, that they wait until
Angelo reaches the team again; nothing when they are off (that has its own
line). 2.2.0 final audit: a signed-in person under RequireTeamSignIn with
personal connections allowed was offered the team alone, and offline the page
promised personal connections that it hid and refused.

* **Coding agents on team connections reach only the gateway.** Claude Code
  and Codex run behind a proxy setting that refuses every host but the
  gateway, and Claude Code's optional traffic (telemetry, error reports,
  update checks) is off. WebFetch's domain check and its page fetch go
  through the gateway, which runs Anthropic's domain check and fetches the
  page (``ai_providers.rst``, "Team connections reach only the gateway"). No
  extra host needs to be allowed for them.

* **TLS inspection.** Angelo verifies TLS with its bundled root certificates.
  A network that re-signs TLS with its own root needs that root in
  ``ExtraCACertificates``. Without it Angelo's own requests end at the
  handshake, and each says so: the team account, the team library, the Angelo
  Library's downloads and the update check name the origin whose certificate
  was not verified and this setting (``team_errors.UNTRUSTED``; the transports
  mark the failure, ``NotSent.untrusted`` and ``NetworkError.untrusted``),
  never "check your network", which is fine there and where a retry never
  helps. An operating system that trusts the root does not change this on
  macOS: Blender's Python has no other roots. API-key connection checks use the same extra roots
  as generation and team requests, with certificate and hostname verification
  still required. A chain holding a key Angelo distrusts (a certificate
  authority's compromised key) is refused even under an added root. The coding agents (Codex and Claude Code) are separate
  programs, and neither inherits a certificate variable from the environment:
  Claude Code receives the file as ``NODE_EXTRA_CA_CERTS`` and Codex as
  ``CODEX_CA_CERTIFICATE``; each adds it to the system's roots.
* **Custom model endpoints reach only their own server.** A coding agent on one
  of your organization's model servers (``CustomEndpoints``) connects straight to
  that server's host, from the member's computer, without a proxy, and every
  other host is refused, as for team connections. Allow that host from members'
  computers; the Angelo gateway is not in the path.
* **Proxies.** Angelo's own requests to the console and gateway don't use an
  HTTP proxy yet; a network that only allows outbound traffic through a proxy
  can't sign in. The update check and crash reports carry no credential and do
  follow the system proxy (``HTTPS_PROXY``/``NO_PROXY``, macOS network
  settings, the Windows proxy setting; no PAC files). On personal
  connections the coding agents honour the standard ``HTTPS_PROXY`` and
  ``NO_PROXY`` variables. On team connections Angelo sets them itself, so the
  agents reach the gateway directly, as Angelo does, and nothing else.
* **Updates and crash reports** are described in ``updates_and_reports.rst``:
  what the update check sends (one request a day, no identifier), how to mirror
  the signed file for ``UpdateFeedURL``, and what a crash report contains.
* **Agent usage reports.** While someone is signed in to the organization,
  Angelo reports to that organization's console how many agent tasks they
  finished on team connections and the longest one, per day, provider and
  model, about every 15 minutes and at quit (``ai_providers.rst``, "Agent
  usage reports"). Nothing else is sent: no prompt, file, token count or cost.
  No policy key turns it off; it goes only to the console your policy pins.

Credentials on the computer
===========================

Angelo keeps the sign-in in the operating system's credential store, never in
a file: the macOS login Keychain, Windows Credential Manager or the Linux
Secret Service. Three items per sign-in, all removed by Sign out:

* ``studio.hyperbond.angelo.team-sign-in``: the console's refresh token (60
  days if unused, rotated on every renewal);
* ``studio.hyperbond.angelo.team-access-token``: the current 10-minute access
  token, so Angelo's windows and restarts share it instead of each renewing
  the sign-in;
* ``studio.hyperbond.angelo.team-grant-key``: the key the coding agents use
  with the gateway (12 hours), shared by Angelo's windows.

Provider keys never reach the computer: the gateway adds them.

What needs a Windows run
========================

Checked on Windows Server 2022 against the in-process fake console, as SYSTEM
and in a signed-in desktop session (``app_identity.rst``, "Windows
validation"): the Credential Manager items, sign-in through the loopback
(127.0.0.1 only, no firewall rule added) with the sign-in page opened in the
default browser, the team lock across two processes (released when the holder
is killed), the policy reader (REG_SZ, REG_DWORD, REG_MULTI_SZ, REG_EXPAND_SZ,
HKLM over HKCU, unusable values restrictive) and Sign out. Still to run there:

* A sign-in against a real console, and the status bar's account item in
  Angelo's own window.
* Claude Code and Codex team runtimes launched with the gateway route and the
  grant key (``team_runtime.py``), and ``ExtraCACertificates`` with a TLS
  inspecting proxy.

The organization's own policy
=============================

Owners and admins can also set a **desktop app policy** in the console, for
everyone signed in to the organization: personal connections, local CLI
access, voice and collaborators on or off, external AI apps (on or off, which
apps, whether they may give Angelo's agent work), add-ons that accept
connections, and an admin contact. The console's app list and this computer's
``ExternalApps`` meet: only apps both allow may connect. Angelo
receives it with every sign-in renewal and combines it with the machine
policy: for each switch the stricter value wins, and the machine policy's
``AdminContact`` comes first. Only the machine policy decides where people
sign in (``ConsoleURL``, ``GatewayURL``, ``Organization``, ``EmailDomains``,
``RequireTeamSignIn``) and adds TLS roots. Angelo keeps the last policy it
received, so it still applies when the computer is offline; signing out
removes it. That kept copy is a file in the person's own folder: a program running
as them can change it, so it is a convenience for working offline, and only this
computer's policy holds regardless of it. The same holds for the policy Angelo
receives at each renewal on Windows and Linux, where any program running as the
person can rewrite the shared sign-in record every Angelo process reads; on macOS
the Keychain keeps a rewritten record unreadable until the person approves Angelo
(see "Without Angelo's window" under "External AI apps"). A policy the console sends that Angelo
can't use (not an object) counts as the strictest one; a console that sends none
leaves the machine policy alone. When this computer's policy requires the team sign-in
(``RequireTeamSignIn``, or ``AllowPersonalConnections`` false) and no
organization policy is known (signed out, or no usable saved copy), Angelo
applies the strictest one: every switch the console sends reads as off, and no
external AI app or add-on server is allowed, until the signed-in organization's
policy arrives (and what that locks says to sign in). A console this computer's
policy makes unusable counts as no copy at all. Without that requirement, use the
machine policy for what must hold whether or not anyone is signed in. Processes an
AI app starts (the MCP launcher and an Angelo it opens without a window) use the
folders and addresses the person's Angelo recorded when it last listened for apps,
not ones these variables in the app's own MCP settings name: the account store and
studio library as the window resolved them (``ANGELO_CONNECTIONS_DIR``,
``ANGELO_LIBRARY_DIR``, or their defaults under the window's own home folder), the
console and gateway (``ANGELO_CONSOLE_URL``, ``ANGELO_GATEWAY_URL``), the asset
library, update feed and crash report addresses (``ANGELO_LIBRARY_URL``,
``ANGELO_UPDATE_FEED_URL``, ``ANGELO_CRASH_REPORT_URL``), and the motion folder
whose private runtime a motion job runs (``ANGELO_MOTION_DIR``). The state folder where
that record lives is the app's to name (``--state-dir``, ``ANGELO_STATE_DIR``):
it is how the launcher finds Angelo's window and the app's key. So the record
holds only for processes started against the person's own state folder. Under a
required team sign-in, a folder the app names holds no organization policy unless
the app also put a copy there, which is the kept copy's caveat above: only this
computer's policy holds against that. Setting ``ConsoleURL`` in this computer's
policy pins the console too. The console's admin contact follows the same rule as
``AdminContact``: one line, at most 200 characters.

**Approval switches: managed policy today.** ``AllowAutoApproval`` and
``RequireAskForEdits`` are enforced from the machine policy (MDM, Group Policy,
``/etc/angelo/policy.json``) today. The console does not send them yet; Angelo
already reads them from a token answer's policy as ``allowAutoApproval`` and
``requireAskForEdits`` and enforces them once the console supports them, the
stricter of the two policies winning, so an organization could then keep Auto
edits while every script is reviewed. How a sent value reads: a missing
``allowAutoApproval`` leaves it on and any value but ``true`` (``null``
included) turns it off; a missing or ``null`` ``requireAskForEdits`` leaves it
off, ``false`` keeps it off, and any other value turns it on.

With ``Organization`` set, Angelo asks the console to pre-select that
organization on the allow screen; a sign-in to another organization is still
revoked at once. When the console has ended someone's sign-in, the next
sign-in fills in that account's email for them.

Not supported yet
=================

* HTTP proxy support for Angelo's own console and gateway requests, and ADMX
  templates for Windows.
