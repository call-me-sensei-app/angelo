# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The bench's CLIs live where Angelo's own trust rule accepts them, and the bench proves it before anything billed.

2.2.0's cli_windows refuses a CLI in a folder another account can change. The bench prep granted its user group Modify
over all of C:\\angelo\\bench, where the stock Codex and Claude CLIs lived, so the gates' Angelo refused both (the Sol
rehearsal with the 2.2.0 MSI). Maintainer ruling 2026-12-01: the CLIs go to an administrators-only folder (owner
Administrators, SYSTEM and Administrators write, Users read and execute), recorded in the receipt, and judged with
Angelo's own check before any billed step. Review of ee10003d7eb: nothing staged or run from the bench's writable
folders, a verdict that names every program and PATH's copies, read-back of the access, the receipt the session reads
kept where the bench user cannot change it, and a resumed campaign held to the receipt's programs.
"""

import suite_isolation  # noqa: F401

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

from host_test_policy import environment_skip, required_skip

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
SCRIPTS = ROOT / "scripts/angelo"
ADDONS = ROOT / "scripts/addons_core"
CHECKER = SCRIPTS / "bench_cli_trust.py"
RULED_SDDL = "O:BAD:PAI(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;0x1200a9;;;BU)"
WRITE_BITS = 0x40000000 | 0x10000000 | 0x000D0156   # GENERIC_WRITE, GENERIC_ALL, DELETE/WRITE_DAC/WRITE_OWNER, writes

sys.path.insert(0, str(SCRIPTS))
import bench_cli_trust  # noqa: E402


def text(name):
    return (SCRIPTS / name).read_text(encoding="utf-8")


def section(source, start, end):
    begin = source.index(start)
    return source[begin:source.index(end, begin)]


class CliFolderContract(unittest.TestCase):
    def test_both_clis_install_into_the_protected_root_from_an_administrators_only_stage(self):
        tools, cli = text("windows_bench_tools.ps1"), text("windows_bench_cli.ps1")
        self.assertIn('. (Join-Path $PSScriptRoot "windows_bench_cli.ps1")', tools)
        self.assertIn('$BenchCliRoot = Join-Path $env:ProgramFiles "AngeloBenchCli"', cli)
        claude = section(tools, "function Install-ClaudeCode", "function Install-StockCodex")
        codex = section(tools, "function Install-StockCodex", "function Install-StockBlender")
        self.assertIn('$folder = Join-Path $BenchCliRoot "claude-$Version"', claude)
        self.assertIn('$root = Join-Path $BenchCliRoot "codex-stock-$Version"', codex)
        for body, folder in ((claude, "$folder"), (codex, "$root")):
            judged = body.index("$protected = Test-BenchCliProtected " + folder)
            self.assertLess(judged, body.index("Protect-BenchCliFolder " + folder), "an exposed cache is never reused")
            self.assertIn("if (-not $protected -or -not (Test-BenchCliInstalled " + folder, body)
            protect = body.index("Protect-BenchCliFolder " + folder)
            self.assertLess(protect, body.index("Test-BenchCliInstalled " + folder), "the ruled list first")
            self.assertLess(body.index("$stage = New-BenchCliStage"), body.index("} finally {"))
            self.assertIn("Remove-Item -LiteralPath $stage -Recurse -Force", body, "the stage never outlives the install")
            self.assertIn('staged = "administrators-only"', body)
            self.assertIn("files = (Get-BenchCliInventory", body, "what was installed, checked at every preparation")
            self.assertEqual(body.count("Protect-BenchCliFolder " + folder), 2, "put back, then again after an install")
            self.assertIn("acl = Get-BenchCliAcl", body, "the receipt records the folder's owner and access list")
            self.assertNotRegex(body, r"Join-Path \$Bench\b", "nothing of the bench's writable folders is used")
        self.assertIn('& $BenchNpm install -g --no-fund --no-audit --prefix $stage', claude)
        self.assertIn('$BenchNpm = Join-Path $env:ProgramFiles "nodejs\\npm.cmd"', cli, "never found on PATH")
        self.assertIn('$BenchTar = Join-Path $env:SystemRoot "System32\\tar.exe"', cli)
        self.assertIn("Get-ChildItem -LiteralPath $stage -Recurse -Filter \"claude.exe\"", claude)
        for marker in ("$archive = Join-Path $stage $asset", "Invoke-WebRequest $entry.browser_download_url -OutFile $archive",
                       "if ($actual -ne $published)", "& $BenchTar -xzf $archive -C $root"):
            self.assertIn(marker, codex)
        self.assertLess(codex.index("if ($actual -ne $published)"), codex.index("$BenchTar -xzf"), "checked before unpacking")
        self.assertNotIn("Get-Download", codex, "never the bench's download cache")

    def test_an_install_counts_only_when_staged_and_unchanged(self):
        installed = section(text("windows_bench_cli.ps1"), "function Test-BenchCliInstalled", "function Set-BenchCliPath")
        for check in ('$recorded.staged -ne "administrators-only"', "$recorded.version -ne $Version", "Get-BenchCliInventory $Folder"):
            self.assertIn(check, installed)

    def test_the_ruled_access_list_lets_no_one_but_system_and_administrators_write(self):
        cli = text("windows_bench_cli.ps1")
        self.assertIn(f'$BenchCliSddl = "{RULED_SDDL}"', cli)
        owner, dacl = RULED_SDDL.split("D:")
        self.assertEqual(owner, "O:BA")
        self.assertTrue(dacl.startswith("PAI("), "protected: nothing inherited from Program Files or above")
        aces = [ace.split(";") for ace in dacl[len("PAI("):-1].split(")(")]
        for kind, flags, rights, _, _, who in aces:
            self.assertEqual((kind, flags), ("A", "OICI"))
            if who not in ("SY", "BA"):
                self.assertEqual(who, "BU")
                self.assertEqual(int(rights, 16) & WRITE_BITS, 0, "Users may read and execute only")
        protect = section(cli, "function Protect-BenchCliFolder", "function Get-BenchCliRuleProblem")
        self.assertIn('$ErrorActionPreference = "Stop"', protect, "a failed write stops, whatever the caller's preference")
        self.assertLess(protect.index("Set-BenchCliAcl $BenchCliRoot"), protect.index("Set-BenchCliAcl $Folder"),
                        "the shared root is put back too")
        self.assertIn("/reset /T /C /Q", protect, "what the folder holds inherits only the ruled list")
        self.assertIn('/setowner "*$BenchAdministrators" /T /C /Q', protect)
        self.assertTrue(protect.rstrip().endswith("Assert-BenchCliAcl $Folder\n}"), "read back as its last step")
        readback = section(cli, "function Assert-BenchCliAcl", "function Get-BenchCliAcl")
        for check in ("Assert-BenchCliNoLink $level", "Get-BenchCliRuleProblem $level $true",
                      "Assert-BenchCliNoLink $item.FullName", "Get-BenchCliRuleProblem $item.FullName $false"):
            self.assertIn(check, readback)
        rules = section(cli, "function Get-BenchCliRuleProblem", "function Assert-BenchCliAcl")
        for check in ("$owner -eq $BenchAdministrators -and $rules -eq $expected -and $form",
                      '$applies = if ((Get-Item -LiteralPath $Path -Force).PSIsContainer) { "=3=0" } else { "=0=0" }',
                      "=$([int]$_.InheritanceFlags)=$([int]$_.PropagationFlags)",
                      "$acl.AreAccessRulesProtected -and $own", "-not $acl.AreAccessRulesProtected -and -not $own",
                      'if ("$($_.AccessControlType)" -ne "Allow")'):
            self.assertIn(check, rules, "the entries themselves are read back, inherited ones included")
        self.assertIn('$BenchCliRules = "S-1-5-18=2032127,S-1-5-32-544=2032127,S-1-5-32-545=1179817"', cli)
        self.assertEqual(0x1200A9, 1179817, "Users' read and execute as the SDDL grants it")
        self.assertLess(protect.index("Assert-BenchCliNoLink $_.FullName"), protect.index("Set-BenchCliAcl $BenchCliRoot"),
                        "links are refused before the first inheritable write")
        protected = section(cli, "function Test-BenchCliProtected", "function Get-BenchCliAcl")
        self.assertIn("if ($null -eq $script:benchCliRootBefore) {", protected, "the root is judged once, before any repair")
        nolink = section(cli, "function Assert-BenchCliNoLink", "function Set-BenchCliAcl")
        self.assertIn("[AngeloBenchFs]::Links($item.FullName) -gt 1", nolink, "a hard link carries a repair outside")
        self.assertIn("GetFileInformationByHandle", cli)
        writes = section(cli, "function Set-BenchCliAcl", "function Protect-BenchCliFolder")
        self.assertLess(writes.index("Assert-BenchCliNoLink $Folder"), writes.index("New-Item"), "no write through a link")
        self.assertEqual(writes.count("-ErrorAction Stop"), 3)
        self.assertLess(protect.index("Assert-BenchCliNoLink $_.FullName"), protect.index("/reset /T"))

    def test_path_holds_exactly_this_preparations_cli_folders_first(self):
        path = section(text("windows_bench_cli.ps1"), "function Set-BenchCliPath", "function Get-BenchCliPrograms")
        self.assertIn('("^" + [regex]::Escape("$Bench\\cli") + "$")', path, "bench\\cli itself, nothing below it")
        self.assertIn('[regex]::Escape("$Bench\\codex-stock-") + "\\d+(\\.\\d+)+([-+][\\w.+-]+)?(\\\\|$)"', path,
                      "a stock Codex version folder only (never codex-stock-tools)")
        self.assertIn("$entry -match $_", path)
        self.assertIn("Use-BenchSafePath $Bench", path, "this process then finds nothing in the bench")
        self.assertIn("$path = (@($Folders) + $kept) -join \";\"", path)
        self.assertIn("$entry -notin $current", path, "a folder already there moves to the front")
        self.assertIn("function Get-BenchPathEntry([string]$Entry) { $Entry.Trim().Trim('\"').TrimEnd(\"\\\") }",
                      text("windows_bench_cli.ps1"), "quoted or slash-ended entries compare as the folder")
        stage = section(text("windows_final_runs.ps1"), "function Prepare-Bench", "# 3-4.")
        self.assertNotIn("Add-MachinePath", stage)
        self.assertLess(stage.index("Use-BenchSafePath $bench"), stage.index("choco install"),
                        "the bench's folders leave this process's PATH before any tool is looked up")
        self.assertEqual(stage.count("[Environment]::SetEnvironmentVariable"), 0, "one machine PATH write (Set-BenchCliPath)")
        self.assertIn('node = "$(& $BenchNode --version)"; npm = "$(& $BenchNpm --version)"',
                      section(text("windows_final_runs.ps1"), "function Prepare-Bench", "if ($Setup) {"))
        self.assertNotIn("& icacls.exe", text("windows_final_runs.ps1"), "the grants run icacls by full path too")
        safe = section(text("windows_bench_cli.ps1"), "function Use-BenchSafePath", "function Set-BenchCliPath")
        self.assertIn('-not $entry.StartsWith("$Bench\\", [StringComparison]::OrdinalIgnoreCase)', safe)
        self.assertNotIn("SetEnvironmentVariable", safe, "the machine PATH is not changed while a session may start")
        self.assertLess(stage.index("Set-BenchCliPath $bench"), stage.index("$cliTrust = Assert-BenchCliTrusted $python313"))

    def test_every_program_of_both_packages_is_judged_and_required_ones_even_when_absent(self):
        programs = section(text("windows_bench_cli.ps1"), "function Get-BenchCliPrograms", "function Assert-BenchCliTrusted")
        self.assertIn('(Join-Path $folder "PROVENANCE.json") -Raw -ErrorAction Stop', programs, "the recorded inventory")
        self.assertIn('Where-Object { $_ -like "*.exe" }', programs)
        self.assertNotIn("SilentlyContinue", programs, "a folder the user cannot list never shrinks the set")
        self.assertIn('if ($recorded.staged -ne "administrators-only" -or @($needed | Where-Object { $_ -notin $names }).Count)', programs,
                      "the inventory must name the receipt's own program (and Codex's host)")
        self.assertIn("Where-Object { $_.Value -is [string] -and $_.Value -cmatch '^[0-9a-f]{64}$' }", programs,
                      "entries are file digests (strings, never arrays)")
        self.assertIn("$programs += @($Facts.tools.cli_trust.programs.PSObject.Properties.Name)", programs,
                      "the session judges at least what the preparation judged")
        self.assertIn('(Join-Path (Split-Path $Facts.codex) "codex-code-mode-host.exe")', programs)
        self.assertIn('throw "$cli is not in ${BenchCliRoot}: prepare', programs, "a receipt naming another folder is refused")
        inventory = section(text("windows_bench_cli.ps1"), "function Get-BenchCliInventory", "function Test-BenchCliInstalled")
        self.assertIn('$ErrorActionPreference = "Stop"', inventory)
        self.assertIn("Where-Object { $_.FullName -ne $receipt }", inventory, "only the root receipt is left out")

    def test_only_a_verdict_naming_every_program_and_paths_copies_passes(self):
        trusted = section(text("windows_bench_cli.ps1"), "function Assert-BenchCliTrusted", "function Assert-BenchSessionClis")
        self.assertIn('& $Python -I -B $checker --addons $AddonsCore --on-path "claude=$($Facts.claude)" '
                      '--on-path "codex=$($Facts.codex)" @programs', trusted)
        for check in ("$code -notin 0, 3 -or -not $verdict", "$verdict.ok -ne $true", '"$($verdict.programs.$_)" -ne $_',
                      "$refused", "$elsewhere",
                      "the bench CLI check could not run: $env:USERNAME cannot reach the Python"):
            self.assertIn(check, trusted)

    def test_preparation_session_sign_in_and_preboot_judge_before_any_cli_runs(self):
        stage = text("windows_final_runs.ps1")
        prepare = section(stage, "function Prepare-Bench", "if ($Setup) {")
        self.assertIn("cli_trust = $cliTrust", prepare, "the preparation's verdict is in the receipt")
        self.assertIn('Set-Content (Join-Path $state "facts.json") $json; Write-BenchFacts $json', prepare)
        self.assertIn("function Read-Facts { Read-BenchFacts }", stage,
                      "the session and sign-in read the receipt the bench user cannot change")
        session = section(stage, "if ($Session) {", "& $py $finalRuns status")
        self.assertIn('$facts = Read-BenchSessionFacts (Join-Path $out "CLI-TRUST-$Nonce.json")', session,
                      "an untrusted receipt is recorded as the refusing step")
        check = session.index('Assert-BenchSessionClis $py $facts $resumed (Join-Path $out "CLI-TRUST-$Nonce.json")')
        self.assertIn('if (Get-BenchSessionInput) { $resumed = "" }', session, "a session command resumes no campaign")
        self.assertIn('foreach ($kept in "CLI-TRUST", "CANDIDATE-INVENTORY") {', stage, "the session's records are uploaded")
        self.assertIn('"gs://$Bucket/bench/$($kept.ToLowerInvariant())-$short-$nonce.json") -Optional', stage)
        for billed in ("Use-GateKey $py", "Invoke-BenchSessionCommand", "--authorize-billed-runs", "dry-run", '"init"'):
            self.assertLess(check, session.index(billed), f"judged before {billed}")
        self.assertIn('Invoke-BenchSessionCommand (Join-Path $bench "session-$Nonce") $BenchCliFacts $connections', session)
        sign_in = section(stage, "if ($SignIn) {", "# ------------------------------------------------------------------ the measurement")
        self.assertLess(sign_in.index("Assert-BenchCliTrusted $python313"), sign_in.index("& $facts.claude auth login"))
        self.assertIn("Refresh-Path; Assert-BenchCliTrusted $python313", sign_in, "an RDP shell opened before the install")
        preboot = section(text("windows_bench_preboot.ps1"), "function Assert-PrebootReady", "function Wait-PrebootCandidate")
        trust = preboot.index("Assert-BenchCliTrusted $python313")
        self.assertLess(preboot.index("try {"), preboot.index("$known = Read-Facts"), "an untrusted receipt falls back too")
        self.assertLess(trust, preboot.index('$check += @("--claude", $known.claude'), "recorded CLIs run only once accepted")
        self.assertLess(preboot.index("$check += @(\"--claude\""), preboot.index("} catch {"))

    def test_a_resumed_campaign_runs_only_the_receipts_programs(self):
        cli = text("windows_bench_cli.ps1")
        session = section(cli, "function Use-BenchCheckedConfig", "function Read-BenchSessionFacts")
        self.assertIn('Join-Path $Campaign "CONFIG.json"', session)
        self.assertIn("[string]::Equals($_.Name, $pair[0], [StringComparison]::Ordinal)", session,
                      "looked up by its exact name, as Python reads it")
        self.assertIn("$named.Count -eq 1 -and $named[0].Value -is [string]", session, "one string, never an array")

        stage = text("windows_final_runs.ps1")
        self.assertIn("$select = @(); Use-BenchCheckedConfig $facts $py $campaign", stage, "checked again after the keys and init")
        session_part = section(stage, "if ($Session) {", "if (-not $Stage)")
        self.assertLess(session_part.index("Use-BenchCheckedConfig $facts $py $campaign"), session_part.index("--authorize-billed-runs"))
        for field in ('@("claude", $Facts.claude)', '@("codex", $Facts.codex)', '@("python", $Python)',
                      '@("candidate", $Facts.candidate)'):
            self.assertIn(field, session)
        self.assertIn('throw "the campaign $Campaign was set up with other programs', session)
        self.assertIn("$same = $saved -match '^[A-Za-z]:\\\\' -and [string]::Equals([IO.Path]::GetFullPath($saved), "
                      "[IO.Path]::GetFullPath($pair[1]), [StringComparison]::OrdinalIgnoreCase)", session,
                      "a blank, drive-relative or root-relative field never passes")
        self.assertIn('if ($Campaign -and (Test-Path -LiteralPath (Join-Path $Campaign "CONFIG.json"))) {', session,
                      "no path is built from an empty campaign (a session command)")
        self.assertIn("$env:ANGELO_BENCH_CHECKED_CONFIG_SHA256 =", session, "the run reads only the file checked")
        self.assertIn("[ordered]@{ ok = $false; user = $env:USERNAME; step = $step; error =", session, "the refusing step")
        self.assertLess(session.index('$step = "resume"'), session.index('step = "done"'), "ok only after the resume check")

    def test_the_receipt_is_written_new_and_read_only_while_protected(self):
        cli = text("windows_bench_cli.ps1")
        write = section(cli, "function Write-BenchFacts", "function Read-BenchFacts")
        order = [write.index(marker) for marker in ("Set-Content -LiteralPath $temp $Json", '/setowner "*$BenchAdministrators"',
                                                     "Assert-BenchCliNoLink $temp", "Get-BenchCliRuleProblem $temp $false",
                                                     "[AngeloBenchFs]::Replace($temp, $BenchCliFacts)")]
        order.append(write.rindex("Get-BenchCliRuleProblem $BenchCliFacts $false"))   # The final read-back, after the rename.
        self.assertEqual(order, sorted(order))
        self.assertIn("(Get-FileHash -LiteralPath $temp).Hash -eq (Get-FileHash -LiteralPath $BenchCliFacts).Hash", write,
                      "the same receipt is not replaced while a session reads it")
        self.assertIn("if ($try -ge 40) { throw }; Start-Sleep -Milliseconds 250", write, "a reader's handle is waited out")
        read = cli[cli.index("function Read-BenchFacts"):]
        self.assertLess(read.index("Get-BenchCliRuleProblem $check[0] $check[1]"), read.index("Get-Content -LiteralPath $BenchCliFacts"))
        self.assertIn("@(@($BenchCliRoot, $true), @($BenchCliFacts, $false))", read)

    def test_no_double_quoted_string_reads_a_name_followed_by_a_colon_as_a_scoped_variable(self):
        """PowerShell reads "$Name:" as a scope or drive qualifier: "$cli is not in $BenchCliRoot: ..." failed to parse,
        and every mode of the dot-sourcing stage with it (review r2). ${Name} or $($Name) is the safe form."""
        import re
        hazard = re.compile(r'"[^"\n]*(?<![`$])\$(?!(?:env|global|script|local|private|using|variable|function):)'
                            r'[A-Za-z_][A-Za-z0-9_]*:(?!:)')
        for name in ("windows_bench_cli.ps1", "windows_bench_tools.ps1", "windows_bench_preboot.ps1", "windows_final_runs.ps1"):
            for number, line in enumerate(text(name).splitlines(), 1):
                code = line.split(" #", 1)[0] if not line.lstrip().startswith("#") else ""
                with self.subTest(script=name, line=number):
                    self.assertIsNone(hazard.search(code), line)

    def test_no_function_assigns_a_variable_named_like_a_parameter_in_another_case(self):
        """PowerShell variable names ignore case: `$verdict = ...` in a function with a `$Verdict` parameter overwrote the
        path the session's verdict is written to, and the session died writing it (unbilled Opus dry on
        angelo-win-ab-opus at 37e24658eab, 2026-12-01). A different spelling of a parameter is never a new variable."""
        import re
        for name in ("windows_bench_cli.ps1", "windows_bench_tools.ps1", "windows_bench_preboot.ps1", "windows_final_runs.ps1",
                     "windows_bench_session_command.ps1", "windows_session_start.ps1"):
            source = text(name)
            for found in re.finditer(r"^function ([\w-]+)\s*(?:\(([^)]*)\))?\s*\{", source, re.M):
                depth, end = 1, found.end()
                while depth and end < len(source):   # The function's own body, braces matched.
                    depth += {"{": 1, "}": -1}.get(source[end], 0)
                    end += 1
                body = source[found.end():end]
                params = set(re.findall(r"\$(\w+)", found.group(2) or ""))
                block = re.search(r"^\s*param\s*\(([^)]*)\)", body, re.M)
                params |= set(re.findall(r"\$(\w+)", block.group(1))) if block else set()
                for assigned in re.findall(r"(?<![\w$`])\$(\w+)\s*=(?!=)", body):
                    for param in params:
                        with self.subTest(script=name, function=found.group(1), variable=assigned):
                            self.assertFalse(assigned.lower() == param.lower() and assigned != param,
                                             f"${assigned} is the parameter ${param}")

    def test_on_windows_the_session_check_writes_its_verdict_where_it_was_told(self):
        """The session's preflight, run as PowerShell runs it (the checker stubbed): the verdict file is written, both
        when the check passes and when it refuses."""
        shell = shutil.which("powershell.exe") or shutil.which("pwsh")
        if os.name != "nt":
            self.skipTest(environment_skip("Windows PowerShell; Windows CI runs this"))
        if not shell:
            self.skipTest(required_skip("PowerShell is required on Windows"))
        with tempfile.TemporaryDirectory() as folder:
            script = textwrap.dedent(rf'''
                $ErrorActionPreference = "Stop"
                . "{SCRIPTS / "windows_bench_tools.ps1"}"
                function Assert-BenchCliTrusted($Python, $AddonsCore, $Facts) {{ if ($Facts.refuse) {{ throw "refused" }}; [pscustomobject]@{{ ok = $true }} }}
                $verdict = Join-Path "{folder}" "CLI-TRUST.json"
                Assert-BenchSessionClis "C:\x\Angelo\5.3\python\bin\python.exe" ([pscustomobject]@{{ refuse = $false }}) "" $verdict
                if (-not (Get-Content -LiteralPath $verdict -Raw | ConvertFrom-Json).ok) {{ throw "no passing verdict written" }}
                $threw = $false; try {{ Assert-BenchSessionClis "C:\x\Angelo\5.3\python\bin\python.exe" ([pscustomobject]@{{ refuse = $true }}) "" $verdict }} catch {{ $threw = $true }}
                $refusal = Get-Content -LiteralPath $verdict -Raw | ConvertFrom-Json
                if (-not $threw -or $refusal.ok -or $refusal.step -ne "cli-trust") {{ throw "the refusal was not recorded" }}
                exit 0
            ''')
            run = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True, text=True,
                                 timeout=120)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    def test_on_windows_the_bench_scripts_parse(self):
        shell = shutil.which("powershell.exe") or shutil.which("pwsh")
        if os.name != "nt":
            self.skipTest(environment_skip("Windows PowerShell; Windows CI runs this"))
        if not shell:
            self.skipTest(required_skip("PowerShell is required on Windows"))
        for name in ("windows_bench_cli.ps1", "windows_bench_tools.ps1", "windows_bench_preboot.ps1", "windows_final_runs.ps1",
                     "windows_bench_session_command.ps1"):
            script = ("$t = $e = $null; [void][System.Management.Automation.Language.Parser]::ParseFile('%s', [ref]$t, [ref]$e); "
                      "if ($e.Count) { $e | Out-String; exit 1 }" % (SCRIPTS / name))
            run = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True, text=True,
                                 timeout=120)
            self.assertEqual(run.returncode, 0, name + ": " + run.stdout + run.stderr)

    def test_the_check_is_angelos_own_cli_windows_rule(self):
        cli = (ADDONS / "angelo_agent/cli_windows.py").read_text(encoding="utf-8")
        self.assertIn("from .windows_private import program_place", cli, "cli_windows judges with program_place")
        self.assertIn("found = shutil.which(os.path.join(directory, name))", cli, "PATH searched one folder at a time")
        checker = CHECKER.read_text(encoding="utf-8")
        self.assertIn("package.windows_private.program_place", checker)
        self.assertIn("shutil.which(os.path.join(folder, name))", checker, "searched as cli_windows searches")


class FrozenCandidateAccess(unittest.TestCase):
    """The frozen candidate inherits the bench's access (the bench user runs its Python)."""

    def test_freeze_msi_stages_privately_then_gives_the_published_candidate_its_parents_access(self):
        import final_runs_freeze
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            source = root / "Angelo"
            source.mkdir()
            (source / "angelo.exe").write_bytes(b"fixture")
            msi = "c" * 64
            candidate = root / f"candidate-msi-{msi[:12]}"
            made = []

            def fake_freeze(app, into, require_version=False):
                made.append(Path(into).parent)
                Path(into).mkdir(parents=True)
                shutil.copytree(app, Path(into) / Path(app).name)
                return {"app": str(Path(into) / "Angelo"), "executable": str(Path(into) / "Angelo/angelo.exe")}

            inherited = []

            def fake_inherit(folder):
                self.assertTrue((Path(folder) / "RECEIPT.json").is_file(), "after the rename: the published folder")
                inherited.append(Path(folder))

            with mock.patch.object(final_runs_freeze, "freeze", fake_freeze), \
                    mock.patch.object(final_runs_freeze, "inherit_access", fake_inherit):
                final_runs_freeze.freeze_msi(source, candidate, msi)
            self.assertEqual(made[0].parent, root, "staged beside the candidate (one rename publishes it)")
            self.assertTrue(made[0].name.startswith(".msi-freeze-"))
            self.assertFalse(made[0].exists(), "the stage is removed")
            self.assertEqual(inherited, [candidate])
            self.assertEqual(json.loads((candidate / "RECEIPT.json").read_text())["msi_sha256"], msi)
            with mock.patch.object(final_runs_freeze, "freeze", side_effect=RuntimeError("copy failed")):
                with self.assertRaisesRegex(RuntimeError, "copy failed"):
                    final_runs_freeze.freeze_msi(source, root / f"candidate-msi-{'d' * 12}", "d" * 64)
            self.assertEqual(sorted(p.name for p in root.iterdir()), ["Angelo", candidate.name], "nothing left on failure")

    def test_on_windows_the_published_freeze_inherits_its_parents_access(self):
        """Python 3.13's owner-only mkdtemp staging failed this: the candidate kept the stage's list, not the bench's."""
        shell = shutil.which("powershell.exe") or shutil.which("pwsh")
        if os.name != "nt":
            self.skipTest(environment_skip("Windows ACLs; Windows CI runs this"))
        if not shell:
            self.skipTest(required_skip("PowerShell is required on Windows"))
        import final_runs_freeze
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            bench = root / "bench"
            bench.mkdir()
            grant = subprocess.run(["icacls.exe", str(bench), "/grant", "*S-1-5-32-545:(OI)(CI)RX"], capture_output=True,
                                   text=True)
            self.assertEqual(grant.returncode, 0, grant.stdout + grant.stderr)
            source = root / "Angelo"
            source.mkdir()
            (source / "angelo.exe").write_bytes(b"fixture")
            msi = "e" * 64
            candidate = bench / f"candidate-msi-{msi[:12]}"

            def fake_freeze(app, into, require_version=False):
                Path(into).mkdir(parents=True)
                shutil.copytree(app, Path(into) / Path(app).name)
                return {"app": str(Path(into) / "Angelo"), "executable": str(Path(into) / "Angelo/angelo.exe")}

            with mock.patch.object(final_runs_freeze, "freeze", fake_freeze):
                final_runs_freeze.freeze_msi(source, candidate, msi)
            for item in (candidate, candidate / "Angelo/angelo.exe"):
                sddl = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command",
                                       f"(Get-Acl -LiteralPath '{item}').Sddl"], capture_output=True, text=True, timeout=60)
                self.assertRegex(sddl.stdout, r"\(A;[A-Z]*ID;0x1200a9;;;BU\)", f"{item} lacks the bench's inherited grant")

    def test_the_stage_is_tempfiles_private_folder_and_windows_resets_after_publish(self):
        import final_runs_freeze
        source = Path(final_runs_freeze.__file__).read_text(encoding="utf-8")
        body = source[source.index("def freeze_msi"):source.index("def verify_msi")]
        self.assertIn('tempfile.TemporaryDirectory(prefix=".msi-freeze-", dir=into.parent)', body,
                      "private while SYSTEM checks the copy and launches it for --version")
        self.assertLess(body.index("_rename_dir(staged, into)"), body.index("inherit_access(into)"))
        self.assertIn("os.rename(source, target)", source[source.index("def _rename_dir"):source.index("def freeze_msi")])
        self.assertIn('[icacls, str(folder), "/reset", "/T", "/C", "/Q"], check=True', body)
        self.assertIn('"System32", "icacls.exe"', body, "by full path")

    def test_every_frozen_candidate_gets_the_bench_access_back(self):
        freeze = section(text("windows_bench_tools.ps1"), "function Freeze-MsiCandidate", "\n}\n")
        reset = freeze.index("& $BenchIcacls $candidate /reset /T /C /Q")
        self.assertLess(freeze.index('verify-msi $InstallDir $candidate $actual'), reset, "an earlier freeze is repaired too")
        self.assertLess(reset, freeze.index("return [ordered]@{ folder = $candidate"))


class CheckedConfigBinding(unittest.TestCase):
    """A resumed campaign reads only the CONFIG.json the bench session checked (ANGELO_BENCH_CHECKED_CONFIG_SHA256)."""

    def test_the_checked_file_loads_and_a_changed_one_stops(self):
        import hashlib
        import final_runs
        with tempfile.TemporaryDirectory() as folder:
            config = Path(folder) / final_runs.CONFIG
            config.write_text(json.dumps({"claude": "C:/checked/claude.exe"}))
            checked = hashlib.sha256(config.read_bytes()).hexdigest()
            with mock.patch.dict(os.environ, {final_runs.CHECKED_CONFIG_ENV: checked}):
                self.assertEqual(final_runs.load_config(folder)["claude"], "C:/checked/claude.exe")
                config.write_text(json.dumps({"claude": "C:/other/claude.exe"}))
                with self.assertRaisesRegex(SystemExit, "changed after the bench session checked"):
                    final_runs.load_config(folder)
            with mock.patch.dict(os.environ, {final_runs.CHECKED_CONFIG_ENV: ""}):
                self.assertEqual(final_runs.load_config(folder)["claude"], "C:/other/claude.exe", "unset: as before")


class CandidateInventoryRecord(unittest.TestCase):
    """The candidate as the session leaves it, for the release kit to compare with the preparation's anchor."""

    def freeze(self, root):
        import final_runs_freeze
        source = root / "Angelo"
        (source / "5.3").mkdir(parents=True)
        (source / "angelo.exe").write_bytes(b"executable")
        (source / "5.3/module.py").write_text("x = 1\n")
        msi = "f" * 64
        candidate = root / f"candidate-msi-{msi[:12]}"

        def fake_run(arguments, **kwargs):
            if arguments[0] == "/bin/cp":   # macOS clones; the stand-in copies.
                shutil.copytree(arguments[-2], arguments[-1])
            return subprocess.CompletedProcess(arguments, 0, stdout="Angelo fixture\n")

        with mock.patch.object(final_runs_freeze.subprocess, "run", side_effect=fake_run), \
                mock.patch.object(final_runs_freeze, "inherit_access"):
            final_runs_freeze.freeze_msi(source, candidate, msi)
        return candidate, msi

    def record(self, candidate):
        run = subprocess.run([sys.executable, "-I", "-B", str(HERE / "final_runs_freeze.py"), "inventory-record",
                              str(candidate), "1-2-" + "a" * 32], capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stderr)
        return json.loads(run.stdout)

    def test_an_unchanged_freeze_matches_its_receipt_and_a_changed_byte_does_not(self):
        with tempfile.TemporaryDirectory() as folder:
            candidate, msi = self.freeze(Path(folder).resolve())
            receipt = json.loads((candidate / "RECEIPT.json").read_text())
            record = self.record(candidate)
            self.assertEqual(sorted(record), sorted(["schema", "nonce", "candidate", "msi_sha256", "executable_sha256",
                                                     "inventory_sha256", "receipt_inventory_sha256", "ok"]),
                             "the field names the release kit reads")
            self.assertEqual((record["ok"], record["msi_sha256"], record["inventory_sha256"]),
                             (True, msi, receipt["inventory_sha256"]))
            (candidate / "Angelo/5.3/module.py").write_text("x = 2\n")
            changed = self.record(candidate)
            self.assertFalse(changed["ok"])
            self.assertNotEqual(changed["inventory_sha256"], receipt["inventory_sha256"])

    def test_a_receipt_pointing_outside_the_candidate_proves_nothing(self):
        with tempfile.TemporaryDirectory() as folder:
            candidate, _ = self.freeze(Path(folder).resolve())
            receipt = json.loads((candidate / "RECEIPT.json").read_text())
            receipt["app"] = str(Path(folder) / "Angelo")   # The source, outside the frozen copy.
            (candidate / "RECEIPT.json").write_text(json.dumps(receipt))
            record = self.record(candidate)
            self.assertEqual((record["ok"], record["inventory_sha256"]), (False, None))

    def test_an_older_freeze_names_its_msi_from_msi_json(self):
        with tempfile.TemporaryDirectory() as folder:
            candidate, msi = self.freeze(Path(folder).resolve())
            receipt = json.loads((candidate / "RECEIPT.json").read_text())
            del receipt["msi_sha256"]
            (candidate / "RECEIPT.json").write_text(json.dumps(receipt))
            (candidate / "MSI.json").write_bytes(b"\xef\xbb\xbf" + json.dumps({"msi_sha256": msi}).encode())
            record = self.record(candidate)
            self.assertEqual((record["ok"], record["msi_sha256"]), (True, msi), "verify-msi's own reader")

    def test_a_parent_step_in_the_receipt_proves_nothing(self):
        with tempfile.TemporaryDirectory() as folder:
            candidate, _ = self.freeze(Path(folder).resolve())
            receipt = json.loads((candidate / "RECEIPT.json").read_text())
            receipt["app"] = str(candidate / ".." / candidate.name / "Angelo")   # Same tree, reached by a parent step.
            receipt["executable"] = str(Path(receipt["app"]) / "angelo.exe")
            (candidate / "RECEIPT.json").write_text(json.dumps(receipt))
            self.assertEqual(self.record(candidate)["ok"], False)

    def test_a_receipt_naming_a_deeper_copy_of_the_app_proves_nothing(self):
        with tempfile.TemporaryDirectory() as folder:
            candidate, _ = self.freeze(Path(folder).resolve())
            shutil.copytree(candidate / "Angelo", candidate / "spare/Angelo")   # Byte-identical, but not the app run.
            receipt = json.loads((candidate / "RECEIPT.json").read_text())
            receipt["app"] = str(candidate / "spare/Angelo")
            receipt["executable"] = str(candidate / "spare/Angelo/angelo.exe")
            (candidate / "RECEIPT.json").write_text(json.dumps(receipt))
            self.assertEqual(self.record(candidate)["ok"], False, "the app is the candidate's own top folder")

    def test_a_receipt_naming_a_sibling_copy_proves_nothing(self):
        with tempfile.TemporaryDirectory() as folder:
            candidate, _ = self.freeze(Path(folder).resolve())
            shutil.copytree(candidate / "Angelo", candidate / "Angelo-spare")   # Byte-identical sibling of the app run.
            receipt = json.loads((candidate / "RECEIPT.json").read_text())
            receipt["app"] = str(candidate / "Angelo-spare")
            receipt["executable"] = str(candidate / "Angelo-spare/angelo.exe")
            (candidate / "RECEIPT.json").write_text(json.dumps(receipt))
            self.assertEqual(self.record(candidate)["ok"], False, "the candidate holds one app folder")

    def test_the_session_records_it_last_and_the_preparation_anchors_it(self):
        stage = text("windows_final_runs.ps1")
        final = section(stage, "    } finally {", "    exit 0\n}")
        self.assertLess(final.index('Write-BenchCandidateInventory $py $facts (Join-Path $out "CANDIDATE-INVENTORY-$Nonce.json") $Nonce'),
                        final.index('Set-Content (Join-Path $out "DONE-$Nonce")'), "before the stage reads DONE")
        tools = text("windows_bench_tools.ps1")
        freeze = section(tools, "function Freeze-MsiCandidate", "\n}\n")
        self.assertLess(freeze.index("verify-msi"), freeze.index("inventory_sha256 = $receipt.inventory_sha256"))
        write = section(tools, "function Write-BenchCandidateInventory", "\n}\n")
        self.assertIn("inventory-record $Facts.candidate $Nonce", write)
        self.assertIn("ok = $false; error = $why", write, "a record that could not be made says why")
        self.assertIn('catch { Write-Host "== the candidate inventory record was not written', write, "never keeps DONE from being written")


class CheckerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.programs = [self.bin / name for name in ("claude.exe", "codex.exe", "refuse-me.exe")]
        for program in self.programs:
            program.write_bytes(b"program")
            program.chmod(program.stat().st_mode | stat.S_IXUSR)

    def tearDown(self):
        self.temp.cleanup()

    def run_checker(self, addons, *arguments, path=None):
        env = dict(os.environ, PATH=path if path is not None else str(self.bin))
        return subprocess.run([sys.executable, "-I", str(CHECKER), "--addons", str(addons), *map(str, arguments)],
                              capture_output=True, text=True, timeout=60, env=env)

    def fake_addons(self):
        package = self.root / "addons/angelo_agent"
        package.mkdir(parents=True)
        (package / "__init__.py").write_text("raise RuntimeError('the add-on package must not be imported')\n")
        (package / "file_owner.py").write_text("WINDOWS = True\n")
        (package / "windows_private.py").write_text(textwrap.dedent('''
            from . import file_owner
            def program_place(path):
                assert file_owner.WINDOWS
                return None if "refuse" in path else path
        '''))
        return package.parent

    def test_every_program_accepted_passes_and_one_refused_fails_naming_it(self):
        addons = self.fake_addons()
        accepted = self.run_checker(addons, *self.programs[:2])
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        verdict = json.loads(accepted.stdout)
        self.assertEqual((verdict["ok"], verdict["refused"], verdict["missing"]), (True, [], []))
        refused = self.run_checker(addons, *self.programs)
        self.assertEqual(refused.returncode, 3)
        verdict = json.loads(refused.stdout)
        self.assertEqual((verdict["ok"], verdict["refused"]), (False, [str(self.programs[2])]))

    def test_a_missing_program_or_bad_arguments_never_pass(self):
        addons = self.fake_addons()
        missing = self.run_checker(addons, self.programs[0], self.root / "absent.exe")
        self.assertEqual(missing.returncode, 3)
        verdict = json.loads(missing.stdout)
        self.assertEqual((verdict["ok"], verdict["missing"]), (False, [str(self.root / "absent.exe")]))
        self.assertIsNone(verdict["programs"][str(self.root / "absent.exe")])
        self.assertEqual(self.run_checker(self.root / "nowhere", *self.programs[:1]).returncode, 2)
        for bad in (["--on-path", "claude"], ["--on-path", "=x", self.programs[0]], ["--on-path", "a/b=x", self.programs[0]],
                    ["--on-path", "claude=" + str(self.programs[0])]):
            with self.subTest(arguments=bad):
                self.assertEqual(self.run_checker(addons, *bad).returncode, 2)

    def test_path_must_find_the_recorded_copy_first(self):
        # The full file name, so POSIX's shutil.which finds it too; the bench passes the bare name for PATHEXT.
        addons = self.fake_addons()
        other = self.root / "other"
        other.mkdir()
        shutil.copy2(self.programs[0], other / "claude.exe")
        recorded = ["--on-path", f"claude.exe={self.programs[0]}", *self.programs[:2]]
        first = self.run_checker(addons, *recorded, path=os.pathsep.join((str(self.bin), str(other))))
        self.assertEqual(first.returncode, 0, first.stdout)
        found = json.loads(first.stdout)["on_path"]["claude.exe"]
        self.assertTrue(bench_cli_trust.same_file(found, self.programs[0]), found)
        shadowed = self.run_checker(addons, *recorded, path=os.pathsep.join((str(other), str(self.bin))))
        self.assertEqual(shadowed.returncode, 3, "another copy earlier on PATH: the run would start that one")
        self.assertTrue(bench_cli_trust.same_file(json.loads(shadowed.stdout)["on_path"]["claude.exe"], other / "claude.exe"))
        absent = self.run_checker(addons, *recorded, path=str(other.parent / "empty"))
        self.assertEqual((absent.returncode, json.loads(absent.stdout)["on_path"]["claude.exe"]), (3, None))

    def test_a_refused_copy_earlier_on_path_is_passed_over_as_angelo_does(self):
        addons = self.fake_addons()
        refused = self.root / "refuse-folder"
        refused.mkdir()
        shutil.copy2(self.programs[0], refused / "claude.exe")
        result = self.run_checker(addons, "--on-path", f"claude.exe={self.programs[0]}", self.programs[0],
                                  path=os.pathsep.join(("relative", str(refused), str(self.bin))))
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_a_program_approved_as_another_file_is_refused_and_path_reports_the_approved_one(self):
        addons = self.fake_addons()
        (addons / "angelo_agent/windows_private.py").write_text(textwrap.dedent('''
            import os
            from . import file_owner
            def program_place(path):
                return os.path.join(os.path.dirname(path), "elsewhere.exe") if "linked" in path else path
        '''))
        linked = self.bin / "linked.exe"
        linked.write_bytes(b"program")
        linked.chmod(linked.stat().st_mode | stat.S_IXUSR)
        result = self.run_checker(addons, "--on-path", f"linked.exe={linked}", linked)
        verdict = json.loads(result.stdout)
        self.assertEqual((result.returncode, verdict["refused"]), (3, [str(linked)]), "accepted only as itself")
        self.assertTrue(verdict["on_path"]["linked.exe"].endswith("elsewhere.exe"), "what Angelo would start")

    def test_path_entries_are_taken_as_angelo_takes_them(self):
        addons = self.fake_addons()
        quoted = '"%s"' % self.bin   # cli_runtime keeps absolute entries as they are; a quoted one is not absolute
        result = self.run_checker(addons, "--on-path", f"claude.exe={self.programs[0]}", self.programs[0], path=quoted)
        self.assertEqual((result.returncode, json.loads(result.stdout)["on_path"]["claude.exe"]), (3, None))

    def test_the_real_module_loads_without_the_add_on(self):
        # Off Windows program_place returns the path as given; this proves the loader runs the shipped module unchanged.
        result = self.run_checker(ADDONS, *self.programs[:2])
        if os.name == "nt":
            return   # Windows judges real ACLs: WindowsProtectedFolder covers it.
        self.assertEqual(result.returncode, 0, result.stderr)


class WindowsProtectedFolder(unittest.TestCase):
    """On Windows: the ruled folder passes Angelo's real check and reads back; a Users grant is refused, then repaired."""

    def test_protected_folder_passes_a_users_modify_grant_is_refused_and_preparation_repairs_it(self):
        shell = shutil.which("powershell.exe") or shutil.which("pwsh")
        if os.name != "nt":
            self.skipTest(environment_skip("Windows ACLs; Windows CI runs this"))
        if not shell:
            self.skipTest(required_skip("PowerShell is required on Windows"))
        with tempfile.TemporaryDirectory() as folder:
            script = textwrap.dedent(rf'''
                $ErrorActionPreference = "Stop"
                . "{SCRIPTS / "windows_bench_tools.ps1"}"
                $BenchCliRoot = Join-Path "{folder}" "AngeloBenchCli"   # Never the machine's own Program Files folder.
                $cli = Join-Path $BenchCliRoot "cli"
                Protect-BenchCliFolder $cli
                Set-Content (Join-Path $cli "tool.exe") "x"
                Protect-BenchCliFolder $cli
                Assert-BenchCliAcl $cli
                & "{sys.executable}" -I "{CHECKER}" --addons "{ADDONS}" (Join-Path $cli "tool.exe")
                if ($LASTEXITCODE -ne 0) {{ throw "the ruled folder was refused" }}
                & icacls.exe $cli /grant "*S-1-5-32-545:(OI)(CI)M" /T /C /Q | Out-Null
                & "{sys.executable}" -I "{CHECKER}" --addons "{ADDONS}" (Join-Path $cli "tool.exe")
                if ($LASTEXITCODE -ne 3) {{ throw "a folder Users can change was accepted" }}
                $refusedReadBack = $false; try {{ Assert-BenchCliAcl $cli }} catch {{ $refusedReadBack = $true }}
                if (-not $refusedReadBack) {{ throw "the read-back accepted a Users grant" }}
                & icacls.exe $BenchCliRoot /grant "*S-1-5-32-545:(OI)(CI)M" /C /Q | Out-Null
                Protect-BenchCliFolder $cli   # The next preparation puts both the root and the folder back.
                & "{sys.executable}" -I "{CHECKER}" --addons "{ADDONS}" (Join-Path $cli "tool.exe")
                if ($LASTEXITCODE -ne 0) {{ throw "the repaired folder was refused" }}
                exit 0
            ''')
            run = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True,
                                 text=True, timeout=180)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)


if __name__ == "__main__":
    unittest.main()
