# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
<#
.SYNOPSIS
  External AI apps driving Angelo over MCP on Windows, end to end (LIVE, billed): a held desktop-session command.

.DESCRIPTION
  Rendered and queued by gcp_windows_mcp_live.sh to a signed-in bench machine held with
  ANGELO_GCP_STAGES=gui (doc/angelo/external_mcp.rst, "On Windows"). It never signs in and never prints, copies or
  changes a credential: the bench's own profiles under C:\angelo\bench\connections are only read.
    1. installs the release MSI named by -MsiUrl (checked against -MsiSha256), removing any other Angelo first;
    2. when -Overlay lists files, copies exactly those, from the sent tree (C:\angelo\src, the commit under test), over
       the installed app's scripts: a change to shipped Python only, measured on the release it changes. The sent
       tree's files must differ from the installed ones only where listed, so nothing else changes; a real build
       proves the same later;
    3. times the local connection (measure_cli_round_trip.py) with the app's bundled Python;
    4. runs check_external_mcp_clients.py: Claude Code and Codex, signed in on this machine, drive Angelo's agent
       through the launcher and the named pipe;
    5. uploads everything to gs://<bucket>/mcpwin/<nonce>/ and uninstalls the MSI.
  Prints PASS/FAIL per step; exit code 0 only when every step passed.
#>
param(
    [string]$MsiUrl = "@@MSI_URL@@",
    [string]$MsiSha256 = "@@MSI_SHA@@",
    [string]$Overlay = "@@OVERLAY@@",            # Paths under scripts\, ';'-separated.
    [string]$Catalogs = "@@CATALOGS@@",          # "1": the commit changed locale\angelo\po (compiled into the install).
    [string]$Removed = "@@REMOVED@@",            # Paths under scripts\ the commit deleted (removed from the install).
    [string]$Only = "@@ONLY@@",                  # check_external_mcp_clients.py --only (space-separated; empty: none).
    [string]$Suites = "@@SUITES@@",              # Exact runner suite names (space-separated; empty: none).
    [string]$SourceCommit = "@@SOURCE_COMMIT@@",  # The full source pin rendered by the sender.
    [string]$Looks = "@@LOOKS@@",                # ANGELO_QA_EXTERNAL_LOOKS for the suites (language@WxH, ','-separated).
    [string]$SourceDir = "C:\angelo\src",
    [string]$Connections = "C:\angelo\bench\connections"
)
$ErrorActionPreference = "Continue"
$ProgressPreference = "SilentlyContinue"
$env:GIT_NO_REPLACE_OBJECTS = "1"
$scope = "@@RESULT_SCOPE@@"
$nonce = if ($scope -cmatch '^[0-9a-f]{32}$') { $scope } else { Get-Date -Format "yyyyMMdd-HHmmss" }
$work = "C:\angelo\mcpwin\$nonce"
New-Item -ItemType Directory $work -ErrorAction Stop | Out-Null
$failed = 0
$summaryObject = ""
function Step([string]$Name, [bool]$Ok, $Detail) {
    $line = "{0} {1}: {2}" -f $(if ($Ok) { "PASS" } else { "FAIL" }), $Name, ($Detail | ConvertTo-Json -Compress -Depth 6)
    Write-Host $line; [IO.File]::AppendAllText((Join-Path $work "steps.log"), "$line`r`n")
    if (-not $Ok) { $script:failed++ }
}
function New-ResultCreatedPattern([string]$ObjectUrl) {
    '^Created: (' + [regex]::Escape($ObjectUrl) + '#[1-9][0-9]*)\z'
}
function Get-Meta([string]$Name) {
    try { return "$(Invoke-RestMethod -TimeoutSec 5 -Headers @{ 'Metadata-Flavor' = 'Google' } `
            -Uri "http://metadata.google.internal/computeMetadata/v1/instance/attributes/$Name")".Trim() } catch { return "" }
}
$bucket = Get-Meta "angelo-bucket"
# A machine may keep a second bench store for another account (C:\angelo\bench\<account>-connections, beside the
# first, whose single records the bench's discovery needs): its metadata names the one this run uses, as
# windows_mcp_hidden.ps1 reads it.
$defaultStore = $Connections
$namedStore = Get-Meta "angelo-mcp-connections-dir"
if ($namedStore) { $Connections = $namedStore }
$gcloud = (Get-Command gcloud.cmd -ErrorAction SilentlyContinue).Source
if (-not $gcloud) { $gcloud = "C:\Program Files (x86)\Google\Cloud SDK\google-cloud-sdk\bin\gcloud.cmd" }
function Get-AngeloProducts {
    $keys = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*", "HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*",
            "HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*"
    @(Get-ItemProperty -Path $keys -ErrorAction SilentlyContinue | Where-Object { $_.DisplayName -like "Angelo*" })
}
function Remove-Angelo([string]$Tag) {
    foreach ($product in (Get-AngeloProducts)) {
        $code = Split-Path ($product.PSPath -replace "^.*::", "") -Leaf
        if ($code -match "^\{[0-9A-Fa-f-]{36}\}$") {
            Start-Process msiexec.exe -ArgumentList "/x $code /qn /norestart /L*v `"$work\uninstall-$Tag-$code.log`"" -Wait | Out-Null
        }
    }
}

try {
    . "C:\angelo\source-tools\windows_source_send.ps1"
    $revision = Get-SentCommit $SourceDir
    if ($SourceCommit -cnotmatch '^[0-9a-f]{40}([0-9a-f]{24})?$' -or $revision -cne $SourceCommit) {
        throw "the local source does not prove expected commit $SourceCommit (found $revision)"
    }
    Step "source" $true $revision

    # 1. The release MSI, exactly the one named.
    $removeAfter = $true
    Remove-Angelo "before"
    # Outside the run's folder, which is uploaded as its results: the install step records its SHA-256 instead.
    # Emptied first and removed after the run, so MSIs of other names never pile up on the machine's disk.
    $msiDir = "C:\angelo\mcpwin-msi"
    Remove-Item -Recurse -Force $msiDir -ErrorAction SilentlyContinue
    New-Item -ItemType Directory -Force $msiDir | Out-Null
    $msi = Join-Path $msiDir ([IO.Path]::GetFileName($MsiUrl))
    & $gcloud storage cp --quiet $MsiUrl $msi 2>&1 | Out-Null
    $sha = if (Test-Path $msi) { (Get-FileHash $msi -Algorithm SHA256).Hash.ToLowerInvariant() } else { "missing" }
    if ($sha -cne $MsiSha256) { throw "MSI SHA-256 $sha differs from the requested $MsiSha256" }
    $p = Start-Process msiexec.exe -ArgumentList "/i `"$msi`" /qn /norestart /L*v `"$work\install.log`"" -Wait -PassThru
    $product = @(Get-AngeloProducts) | Select-Object -First 1
    $location = if ($product) { [string]$product.InstallLocation } else { "" }
    $exe = if ($location) { Join-Path $location "Angelo.exe" } else { "" }
    Step "install" ($sha -ceq $MsiSha256 -and $p.ExitCode -eq 0 -and $exe -and (Test-Path $exe)) ([ordered]@{
        sha256 = $sha; exit = $p.ExitCode; version = $product.DisplayVersion; location = $location })
    if ($p.ExitCode -ne 0 -or -not ($exe -and (Test-Path $exe))) { throw "no verified installed Angelo" }
    $addon = Get-ChildItem $location -Recurse -Directory -Filter angelo_agent | Where-Object { $_.FullName -match "\\scripts\\addons_core\\angelo_agent$" } | Select-Object -First 1
    $scripts = Split-Path (Split-Path $addon.FullName) -Parent   # <install>\<series>\scripts
    $python = Get-ChildItem (Split-Path $scripts) -Recurse -Filter python.exe -File | Where-Object { $_.FullName -match "\\python\\bin\\python\.exe$" } | Select-Object -First 1

    # 2. The overlay: only the listed files change, and only them differ from the sent tree.
    $listed = @($Overlay -split ";" | Where-Object { $_ })
    $copied = @()
    # Only what the app ships: the driver lists only those (install_rule.py reads CMake's install rule), so release
    # tooling under scripts\angelo is never added, and every listed file is copied (break-it delta3 SHOULD-3).
    foreach ($relative in $listed) {
        $from = Join-Path $SourceDir ("scripts\" + $relative); $to = Join-Path $scripts $relative
        if (-not (Test-Path $from)) { Step "overlay" $false "missing in the sent tree: $relative"; throw "overlay" }
        New-Item -ItemType Directory -Force (Split-Path $to) | Out-Null
        Copy-Item -LiteralPath $from -Destination $to -Force
        $copied += [ordered]@{ file = $relative; sha256 = (Get-FileHash $to -Algorithm SHA256).Hash.ToLowerInvariant().Substring(0, 16) }
    }
    $deleted = @()   # Not $removed: PowerShell names ignore case, and $Removed is the parameter.
    foreach ($relative in @($Removed -split ";" | Where-Object { $_ })) {   # Deleted by the commit.
        $gone = Join-Path $scripts $relative
        if (Test-Path -LiteralPath $gone -PathType Leaf) { Remove-Item -LiteralPath $gone -Force; $deleted += $relative }
    }
    $others = @()
    foreach ($file in (Get-ChildItem (Join-Path $SourceDir "scripts\addons_core\angelo_agent") -Filter *.py -File)) {
        $installed = Join-Path $addon.FullName $file.Name
        if ((Test-Path $installed) -and (Get-FileHash $installed).Hash -ne (Get-FileHash $file.FullName).Hash) { $others += $file.Name }
    }
    Step "overlay" ($others.Count -eq 0) ([ordered]@{ copied = $copied; removed = $deleted; differing_unlisted = $others })
    if ($Catalogs -eq "1") {   # The branch changed Angelo's catalogues: the MSI's angelo.mo predate its strings.
        $locale = Join-Path (Split-Path $scripts) "datafiles\locale"
        $said = (& $python.FullName -B (Join-Path $SourceDir "scripts\angelo\i18n\cli.py") install-mo $locale 2>&1 | Out-String).Trim()
        Step "catalogs" ($LASTEXITCODE -eq 0) $said
    }

    # 3. The local connection's round trip on this machine (the named pipe), with the app's own Python.
    $env:PYTHONIOENCODING = "utf-8"
    $rt = & $python.FullName -B (Join-Path $SourceDir "tests\python\angelo_agent\measure_cli_round_trip.py") --requests 500 --warmup 50 `
        --profile (Join-Path $work "round_trip_profile.txt") 2>&1 | Out-String
    Set-Content (Join-Path $work "round_trip.json") $rt
    Step "round_trip" ($rt -match '"transport": "named pipe"') $rt.Trim()

    # 3b. Native suites on the installed app (GUI ones included: this is the desktop session), unbilled.
    $suiteNames = @($Suites -split " " | Where-Object { $_ })
    if ($Looks) { $env:ANGELO_QA_EXTERNAL_LOOKS = $Looks }   # test_blender_external_mcp's card captures (UI audit MW-2).
    if ($suiteNames.Count -gt 0) {
        $revision = Get-SentCommit $SourceDir
        if ($revision -cne $SourceCommit) { throw "the source changed before the native suites" }
        $installed = Get-Item -LiteralPath $exe -ErrorAction Stop
        $binary = [ordered]@{ path = $installed.FullName; bytes = $installed.Length
            sha256 = (Get-FileHash -LiteralPath $exe -Algorithm SHA256 -ErrorAction Stop).Hash.ToLowerInvariant() }
        # A fresh output root rules out summaries from an earlier runner. Seal the runner's bytes before copying.
        $suiteOut = Join-Path $env:TEMP "mcpwin-suites-$nonce"
        New-Item -ItemType Directory $suiteOut -ErrorAction Stop | Out-Null
        $suiteArgs = @("-B", (Join-Path $SourceDir "tests\python\angelo_agent\run_native_suites.py"), "--binary", $exe, "--gui",
                       "--output", $suiteOut) + @($suiteNames | ForEach-Object { "--include"; $_ })
        # The desktop user differs from the account that received this verified checkout.
        # Give the runner access to this one tree through process-only Git configuration.
        $oldCount = $env:GIT_CONFIG_COUNT
        $gitIndex = [int]$oldCount
        $gitKey = "GIT_CONFIG_KEY_$gitIndex"; $gitValue = "GIT_CONFIG_VALUE_$gitIndex"
        $oldKey = [Environment]::GetEnvironmentVariable($gitKey); $oldValue = [Environment]::GetEnvironmentVariable($gitValue)
        try {
            [Environment]::SetEnvironmentVariable($gitKey, "safe.directory")
            [Environment]::SetEnvironmentVariable($gitValue, (Resolve-Path -LiteralPath $SourceDir -ErrorAction Stop).Path.Replace('\', '/'))
            $env:GIT_CONFIG_COUNT = [string]($gitIndex + 1)
            $ran = Invoke-NativeCapture $python.FullName $suiteArgs
        } finally {
            $env:GIT_CONFIG_COUNT = $oldCount
            [Environment]::SetEnvironmentVariable($gitKey, $oldKey)
            [Environment]::SetEnvironmentVariable($gitValue, $oldValue)
        }
        $suiteCode = $ran.Code
        $said = $ran.Text
        Set-Content (Join-Path $work "suites.log") $said
        $summaries = @(Get-ChildItem -LiteralPath $suiteOut -Directory -Filter "angelo-native-suites-*" |
                       ForEach-Object { Get-Item -LiteralPath (Join-Path $_.FullName "summary.json") -ErrorAction Stop })
        if ($summaries.Count -ne 1) { throw "expected one native suite summary (runner exit $suiteCode)" }
        $summaryDigest = (Get-FileHash -LiteralPath $summaries[0].FullName -Algorithm SHA256 -ErrorAction Stop).Hash.ToLowerInvariant()
        $staged = Join-Path $work "suites"
        Copy-Item -LiteralPath $suiteOut -Destination $staged -Recurse -ErrorAction Stop
        $copiedSummary = Join-Path (Join-Path $staged $summaries[0].Directory.Name) "summary.json"
        if ((Get-FileHash -LiteralPath $copiedSummary -Algorithm SHA256 -ErrorAction Stop).Hash.ToLowerInvariant() -cne $summaryDigest) {
            throw "native suite summary changed while staging the exact bytes"
        }
        $summaryObject = "suites/$($summaries[0].Directory.Name)/summary.json"
        $summary = Get-Content -LiteralPath $copiedSummary -Raw -Encoding UTF8 -ErrorAction Stop | ConvertFrom-Json -ErrorAction Stop
        $passed = @($summary.suites | Where-Object { $_.status -ceq "passed" } | ForEach-Object { $_.name })
        $missing = @($suiteNames | Where-Object { $_ -cnotin $passed })
        $skipped = @($summary.skipped | Where-Object { $_.name -cin $suiteNames } | ForEach-Object { "$($_.name): $($_.reason)" })
        $exact = $skipped.Count -eq 0 -and $passed.Count -eq $suiteNames.Count -and
                 -not (Compare-Object -ReferenceObject $suiteNames -DifferenceObject $passed -CaseSensitive)
        $sourceAfter = Get-SentCommit $SourceDir
        $binaryAfter = (Get-FileHash -LiteralPath $exe -Algorithm SHA256 -ErrorAction Stop).Hash.ToLowerInvariant()
        $ok = $suiteCode -eq 0 -and $summary.success -eq $true -and $summary.interrupted -eq $false -and $exact -and
              $sourceAfter -ceq $SourceCommit -and $binaryAfter -ceq $binary.sha256
        Step "native_suites" $ok ([ordered]@{ exit = $suiteCode; source_revision = $revision; binary = $binary
            summary_sha256 = $summaryDigest; missing = $missing; skipped = $skipped
            tail = ($said.Trim() -split "`n" | Select-Object -Last 30) -join "`n" })
        if (-not $ok) { throw "the exact requested suite set did not pass" }
    }
    if (-not ($Only -split " " | Where-Object { $_ })) { throw "done: no app runs asked" }

    # 4. The apps, signed in on this machine, through the launcher and the pipe.
    $claudeProfile = Get-ChildItem (Join-Path $Connections "claude-profile") -Directory | Select-Object -First 1
    # A store kept for one account may hold no Codex profile; a run that asks only for Claude still names one
    # (check_external_mcp_clients checks only the profiles of the apps it runs), so the default store's fills in.
    $codexProfile = @(Get-ChildItem (Join-Path $Connections "codex-profile") -Directory -ErrorAction SilentlyContinue) +
                    @(Get-ChildItem (Join-Path $defaultStore "codex-profile") -Directory -ErrorAction SilentlyContinue) |
                    Select-Object -First 1
    # The bench preparation records where it installed each CLI (windows_final_runs.ps1, facts.json); else PATH.
    $facts = $null
    try { $facts = Get-Content "C:\angelo\bench\state\facts.json" -Raw | ConvertFrom-Json } catch { }
    $claude = @(@($facts.claude) + (Get-Command claude.cmd, claude.exe -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source) +
                @("$env:ProgramFiles\nodejs\claude.cmd", "C:\angelo\bench\npm\claude.cmd", "$env:APPDATA\npm\claude.cmd") |
              Where-Object { $_ -and (Test-Path $_) }) | Select-Object -First 1
    $codex = @(@($facts.codex) + (Get-Command codex.exe, codex.cmd -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source) +
               @("C:\angelo\bench\codex\codex.exe", "$env:ProgramFiles\nodejs\codex.cmd") |
             Where-Object { $_ -and (Test-Path $_) }) | Select-Object -First 1
    $claudeVersion = if ($claude) { (& $claude --version 2>&1 | Out-String).Trim() } else { "" }
    # Codex at least the agent runtime's pinned version (agent_runtime.json, what bench prep installs): an older one
    # knows no launch model, and ChatGPT refuses it (2.2.0, a Windows test VM: 0.163.0, "model_not_in_accessible_catalog"
    # for gpt-6.2-sol), which a billed run then found only after launching.
    $codexVersion = if ($codex) { ((& $codex --version 2>&1 | Out-String) -replace "[^0-9.]", " ").Trim() -split "\s+" | Select-Object -Last 1 } else { "" }
    $codexPinned = (Get-Content (Join-Path $SourceDir "scripts\addons_core\angelo_agent\agent_runtime.json") -Raw | ConvertFrom-Json).version
    $codexCurrent = try { [version]$codexVersion -ge [version]$codexPinned } catch { $false }
    # Only the apps the asked prompts launch must be here (claude_* prompts: Claude Code, the others: Codex), as
    # check_external_mcp_clients requires; Angelo's own agent runs on the Claude connection when this machine has one,
    # else on the Codex one (2.2.0: a Codex-only machine failed here on its missing Claude profile, and the empty
    # values then shifted every argument after them).
    $families = @($Only -split " " | Where-Object { $_ } | ForEach-Object { if ($_ -like "claude*") { "claude" } else { "codex" } } |
                  Select-Object -Unique)
    $taskProfile, $taskFamily = if ($claudeProfile -and $claude) { $claudeProfile, "claude" } else { $codexProfile, "codex" }
    $needed = @($families) + @($taskFamily) | Select-Object -Unique
    $found = (-not ($needed -contains "claude") -or ([bool]$claude -and [bool]$claudeProfile -and $claudeVersion -notmatch "2\.1\.313")) -and
             (-not ($needed -contains "codex") -or ([bool]$codex -and [bool]$codexProfile -and $codexCurrent)) -and [bool]$taskProfile
    Step "apps_found" $found ([ordered]@{
        needed = ($needed -join " "); task_connection = $(if ($taskProfile) { $taskProfile.Name } else { "" })
        claude = $claude; claude_version = $claudeVersion; codex = $codex; codex_version = $codexVersion; codex_pinned = $codexPinned
        claude_profile = [bool]$claudeProfile; codex_profile = [bool]$codexProfile })
    if (-not $found) { throw "an app the asked prompts launch is missing or older than its pinned version" }
    # Angelo starts only a CLI from a folder no other account can change (windows_private.program_place), and the
    # bench keeps its CLIs under C:\angelo, which inherits Authenticated Users: Modify, so Angelo's own agent refused
    # it (hbm-opus, 2026-11-26). A per-user copy, as a real install is: a private folder that passes the rule
    # (local_endpoint.program_root, which says why when none does), first on PATH for this run, removed after.
    if (($needed -contains "claude") -and $claude -like "*.exe") {
        $helpers = Join-Path $SourceDir "tests\python\angelo_agent"
        $probe = "import sys; sys.path.insert(0, r'$helpers'); import local_endpoint; print(local_endpoint.program_root('angelo-live-cli-'))"
        $ownCli = (& $python.FullName -B -c $probe 2>&1 | Out-String).Trim()
        $made = [bool]$ownCli -and (Test-Path $ownCli)
        Step "private_cli" $made ([ordered]@{ folder = $ownCli; from = $claude })
        if (-not $made) { throw "no private program folder" }
        Copy-Item $claude (Join-Path $ownCli "claude.exe")
        $claude = Join-Path $ownCli "claude.exe"
        $env:PATH = "$ownCli;$env:PATH"
    }
    $claudeAccount, $codexAccount = (Get-Meta "angelo-bench-claude-account"), (Get-Meta "angelo-bench-codex-account")
    if ($claudeAccount) { $env:ANGELO_TEST_CLAUDE_ACCOUNT = $claudeAccount }
    if ($codexAccount) { $env:ANGELO_TEST_CODEX_ACCOUNT = $codexAccount }
    $out = Join-Path $work "clients"
    $arguments = @("-B", (Join-Path $SourceDir "tests\python\angelo_agent\check_external_mcp_clients.py"), "--binary", $exe,
                   "--out", $out, "--connections-dir", $Connections, "--task-connection", $taskProfile.Name)
    if ($needed -contains "claude") { $arguments += @("--claude", $claude, "--claude-config-dir", $claudeProfile.FullName) }
    if ($needed -contains "codex") { $arguments += @("--codex", $codex, "--codex-home", $codexProfile.FullName) }
    $arguments += @("--only") + @($Only -split " " | Where-Object { $_ })
    $said = & $python.FullName @arguments 2>&1 | Out-String
    $code = $LASTEXITCODE
    Set-Content (Join-Path $work "clients.log") $said
    Step "clients" ($code -eq 0) ([ordered]@{ exit = $code; tail = ($said.Trim() -split "`n" | Select-Object -Last 40) -join "`n" })
} catch {
    if ($_.Exception.Message -ne "done: no app runs asked") { Step "run" $false $_.Exception.Message }
} finally {
    if ($removeAfter) { Remove-Angelo "after" }
    if ($msiDir) { Remove-Item -Recurse -Force $msiDir -ErrorAction SilentlyContinue }
    if ($ownCli -and (Test-Path $ownCli)) { Remove-Item -Recurse -Force $ownCli -ErrorAction SilentlyContinue }
    if (-not $bucket) { throw "The live command has no result bucket" }
    $resultDigest = (Get-FileHash -LiteralPath (Join-Path $work "steps.log") -Algorithm SHA256 -ErrorAction Stop).Hash.ToLowerInvariant()
    $resultScope = "gs://$bucket/mcpwin/$nonce/"
    $stepsPattern = New-ResultCreatedPattern ($resultScope + 'steps.log')
    $summaryPattern = if ($summaryObject) { New-ResultCreatedPattern ($resultScope + $summaryObject) }
    # Use the successful upload response itself. A later describe could name a replacement.
    $stepsRefs = @(); $summaryRefs = @()
    & $gcloud storage cp --quiet --recursive --if-generation-match=0 --print-created-message $work "gs://$bucket/mcpwin/" 2>&1 |
        ForEach-Object {
            $line = [string]$_
            if ($line -cmatch $stepsPattern) { $stepsRefs += $Matches[1] }
            if ($summaryPattern -and $line -cmatch $summaryPattern) { $summaryRefs += $Matches[1] }
        }
    if ($LASTEXITCODE -ne 0) { throw "Could not publish live results (gcloud exit $LASTEXITCODE)" }
    if ($stepsRefs.Count -ne 1 -or ($summaryObject -and $summaryRefs.Count -ne 1)) {
        throw "The live results upload did not return exactly one generation for each evidence object"
    }
    Write-Host "results: $resultScope"
    Write-Host "results-sha256: $resultDigest"
    Write-Host "results-steps: $($stepsRefs[0])"
    if ($summaryObject) { Write-Host "results-summary: $($summaryRefs[0])" }
}
exit $failed
