# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
<#
.SYNOPSIS
  Angelo without its window on Windows, end to end (LIVE, billed): a held desktop-session command.

.DESCRIPTION
  Sent with `gcp_windows_mcp_live.sh` (ANGELO_MCP_GUEST_SCRIPT=windows_mcp_hidden.ps1) to a signed-in bench
  machine held at the gui stage. Use the exact selector spelling and leave SUITES unset. Migrate any PS1 selection
  to ANGELO_MCP_GUEST_SCRIPT. It never signs in and never prints, copies or changes a credential: the bench's
  own profiles under C:\angelo\bench\connections are only read.
    1. installs the MSI named by -MsiUrl (checked against -MsiSha256), removing any other Angelo first; built from
       the commit under test (its native GHOST change), so -Overlay is normally empty;
    2. times a hidden session's start-up (measure_hidden_startup.py, not billed) with the app's bundled Python;
    3. runs check_mcp_hidden_window_windows.py: Claude Code, signed in on this machine, drives a hidden session while
       a sampler counts visible windows and the foreground; then the plain client's steps;
    4. uploads everything to gs://<bucket>/mcpwin/hidden-<nonce>/ and uninstalls the MSI.
  Prints PASS/FAIL per step; exit code 0 only when every step passed.
#>
param(
    [string]$MsiUrl = "@@MSI_URL@@",
    [string]$MsiSha256 = "@@MSI_SHA@@",
    [string]$Overlay = "@@OVERLAY@@",            # Paths under scripts\, ';'-separated.
    [string]$Catalogs = "@@CATALOGS@@",          # "1": the commit changed locale\angelo\po (compiled into the install).
    [string]$Removed = "@@REMOVED@@",            # Paths under scripts\ the commit deleted (removed from the install).
    [string]$Only = "@@ONLY@@",                  # "unbilled": only the proof's steps that need no model;
                                                 # "billed_show": only Claude Code's angelo_show (one small run).
    [string]$SourceDir = "C:\angelo\src",
    [string]$Connections = "C:\angelo\bench\connections"
)
$ErrorActionPreference = "Continue"
$ProgressPreference = "SilentlyContinue"
$scope = "@@RESULT_SCOPE@@"
$nonce = if ($scope -cmatch '^[0-9a-f]{32}$') { $scope } else { "hidden-" + (Get-Date -Format "yyyyMMdd-HHmmss") }
$work = "C:\angelo\mcpwin\$nonce"
New-Item -ItemType Directory $work -ErrorAction Stop | Out-Null
$failed = 0
function Step([string]$Name, [bool]$Ok, $Detail) {
    $line = "{0} {1}: {2}" -f $(if ($Ok) { "PASS" } else { "FAIL" }), $Name, ($Detail | ConvertTo-Json -Compress -Depth 6)
    Write-Host $line; Add-Content (Join-Path $work "steps.log") $line
    if (-not $Ok) { $script:failed++ }
}
function Get-Meta([string]$Name) {
    try { return "$(Invoke-RestMethod -TimeoutSec 5 -Headers @{ 'Metadata-Flavor' = 'Google' } `
            -Uri "http://metadata.google.internal/computeMetadata/v1/instance/attributes/$Name")".Trim() } catch { return "" }
}
$bucket = Get-Meta "angelo-bucket"
# A proof passed only when its own report says so: every step it ran passed, of the kind asked (billed or not). An exit
# code alone is not a proof: a process that ended early with 0 (a Windows test machine, 2026-11-26) printed nothing and ran no step.
function Test-ProofReport([string]$Folder, [bool]$Billed) {
    try { $r = Get-Content (Join-Path $Folder "report.json") -Raw | ConvertFrom-Json } catch { return $false }
    $steps = @($r.steps)
    return [bool]($r.passed -eq $true -and $r.billed -eq $Billed -and $steps.Count -gt 0 -and
                  @($steps | Where-Object { $_.ok -ne $true }).Count -eq 0)
}
# A machine may keep a second bench store for another account (C:\angelo\bench\<account>-connections, beside
# the first, whose single records the bench's discovery needs): its metadata names the one this proof uses.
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
    # 1. The MSI, exactly the one named.
    Remove-Angelo "before"
    # Outside the run's folder, which is uploaded as its results: the install step records its SHA-256 instead.
    # Emptied first and removed after the run (as windows_mcp_live.ps1), so MSIs never pile up on the machine's disk.
    $msiDir = "C:\angelo\mcpwin-msi"
    Remove-Item -Recurse -Force $msiDir -ErrorAction SilentlyContinue
    New-Item -ItemType Directory -Force $msiDir | Out-Null
    $msi = Join-Path $msiDir ([IO.Path]::GetFileName($MsiUrl))
    & $gcloud storage cp --quiet $MsiUrl $msi 2>&1 | Out-Null
    $sha = if (Test-Path $msi) { (Get-FileHash $msi -Algorithm SHA256).Hash.ToLowerInvariant() } else { "missing" }
    $p = Start-Process msiexec.exe -ArgumentList "/i `"$msi`" /qn /norestart /L*v `"$work\install.log`"" -Wait -PassThru
    $product = @(Get-AngeloProducts) | Select-Object -First 1
    $location = if ($product) { [string]$product.InstallLocation } else { "" }
    $exe = if ($location) { Join-Path $location "Angelo.exe" } else { "" }
    Step "install" ($sha -ceq $MsiSha256 -and $p.ExitCode -eq 0 -and $exe -and (Test-Path $exe)) ([ordered]@{
        sha256 = $sha; exit = $p.ExitCode; version = $product.DisplayVersion; location = $location })
    if (-not ($exe -and (Test-Path $exe))) { throw "no installed Angelo" }
    $addon = Get-ChildItem $location -Recurse -Directory -Filter angelo_agent | Where-Object { $_.FullName -match "\\scripts\\addons_core\\angelo_agent$" } | Select-Object -First 1
    $scripts = Split-Path (Split-Path $addon.FullName) -Parent   # <install>\<series>\scripts
    $python = Get-ChildItem (Split-Path $scripts) -Recurse -Filter python.exe -File | Where-Object { $_.FullName -match "\\python\\bin\\python\.exe$" } | Select-Object -First 1
    # Only what the app ships: the driver lists only those (install_rule.py, as windows_mcp_live.ps1).
    foreach ($relative in @($Overlay -split ";" | Where-Object { $_ })) {
        $from = Join-Path $SourceDir ("scripts\" + $relative); $to = Join-Path $scripts $relative
        New-Item -ItemType Directory -Force (Split-Path $to) | Out-Null
        Copy-Item -LiteralPath $from -Destination $to -Force
    }
    $deleted = @()   # Not $removed: PowerShell names ignore case, and $Removed is the parameter.
    foreach ($relative in @($Removed -split ";" | Where-Object { $_ })) {   # Deleted by the commit.
        $gone = Join-Path $scripts $relative
        if (Test-Path -LiteralPath $gone -PathType Leaf) { Remove-Item -LiteralPath $gone -Force; $deleted += $relative }
    }
    $others = @()
    foreach ($file in (Get-ChildItem (Join-Path $SourceDir "scripts\addons_core\angelo_agent") -Filter *.py -File)) {
        $installed = Join-Path $addon.FullName $file.Name
        if (-not (Test-Path $installed) -or (Get-FileHash $installed).Hash -ne (Get-FileHash $file.FullName).Hash) { $others += $file.Name }
    }
    Step "installed_is_the_commit" ($others.Count -eq 0) ([ordered]@{ differing = $others })
    if ($Catalogs -eq "1") {   # The branch changed Angelo's catalogues: the MSI's angelo.mo predate its strings.
        $locale = Join-Path (Split-Path $scripts) "datafiles\locale"
        $said = (& $python.FullName -B (Join-Path $SourceDir "scripts\angelo\i18n\cli.py") install-mo $locale 2>&1 | Out-String).Trim()
        Step "catalogs" ($LASTEXITCODE -eq 0) $said
    }

    # 2. Start-up time (not billed).
    $env:PYTHONIOENCODING = "utf-8"
    $tests = Join-Path $SourceDir "tests\python\angelo_agent"
    $startup = & $python.FullName -I (Join-Path $tests "measure_hidden_startup.py") --binary $exe --out (Join-Path $work "startup") --trials 10 2>&1 | Out-String
    Step "startup" ($LASTEXITCODE -eq 0) $startup.Trim()
    # Where that time goes on this machine (not billed): Python, a background start, the add-on, a stock Blender.
    $stock = Get-ChildItem "C:\angelo\bench" -Recurse -Depth 4 -Filter blender.exe -File -ErrorAction SilentlyContinue |
        Select-Object -First 1
    $breakdownArgs = @("-I", (Join-Path $tests "measure_startup_breakdown.py"), "--binary", $exe,
                       "--out", (Join-Path $work "breakdown"))
    if ($stock) { $breakdownArgs += @("--stock", $stock.FullName) }
    $breakdown = & $python.FullName @breakdownArgs 2>&1 | Out-String
    Step "startup_breakdown" ($LASTEXITCODE -eq 0) $breakdown.Trim()

    # 3. Claude Code and the plain client, watched (unbilled: the plain client's steps that need no model).
    if ($Only -eq "unbilled") {
        $said = & $python.FullName -I (Join-Path $tests "check_mcp_hidden_window_windows.py") --binary $exe --unbilled `
            --out (Join-Path $work "proof") 2>&1 | Out-String
        $code = $LASTEXITCODE
        Set-Content (Join-Path $work "proof.log") $said
        foreach ($line in ($said -split "`n" | Where-Object { $_ -match "^(PASS|FAIL) " })) { Write-Host $line.TrimEnd() }
        Step "hidden_proof_unbilled" ($code -eq 0 -and (Test-ProofReport (Join-Path $work "proof") $false)) ([ordered]@{ exit = $code; tail = ($said.Trim() -split "`n" | Select-Object -Last 30) -join "`n" })
        throw "unbilled: done"
    }
    $claudeProfile = Get-ChildItem (Join-Path $Connections "claude-profile") -Directory | Select-Object -First 1
    # The bench preparation records where it installed the CLI (windows_final_runs.ps1, facts.json); else PATH.
    $facts = $null
    try { $facts = Get-Content "C:\angelo\bench\state\facts.json" -Raw | ConvertFrom-Json } catch { }
    $claude = @(@($facts.claude) + (Get-Command claude.cmd, claude.exe -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source) +
                @("$env:ProgramFiles\nodejs\claude.cmd", "C:\angelo\bench\npm\claude.cmd", "$env:APPDATA\npm\claude.cmd") |
              Where-Object { $_ -and (Test-Path $_) }) | Select-Object -First 1
    $claudeVersion = if ($claude) { (& $claude --version 2>&1 | Out-String).Trim() } else { "" }
    Step "claude_found" ([bool]$claude -and [bool]$claudeProfile -and $claudeVersion -notmatch "2\.1\.313") ([ordered]@{
        claude = $claude; claude_version = $claudeVersion; claude_profile = [bool]$claudeProfile; connections = $Connections })
    # Angelo starts only a CLI from a folder no other account can change (windows_private.program_place), and the
    # bench keeps its CLIs under C:\angelo, which inherits Authenticated Users: Modify, so Angelo's own agent refuses
    # it (as windows_mcp_live.ps1 found on hbm-opus, 2026-11-26). A per-user copy, as a real install is: a private
    # folder that passes the rule (local_endpoint.program_root, which says why when none does), first on PATH for
    # this run, removed after.
    if ($claude -like "*.exe") {
        $probe = "import sys; sys.path.insert(0, r'$tests'); import local_endpoint; print(local_endpoint.program_root('angelo-hidden-cli-'))"
        $ownCli = (& $python.FullName -B -c $probe 2>&1 | Out-String).Trim()
        $made = [bool]$ownCli -and (Test-Path $ownCli)
        Step "private_cli" $made ([ordered]@{ folder = $ownCli; from = $claude })
        if (-not $made) { throw "no private program folder" }
        Copy-Item $claude (Join-Path $ownCli "claude.exe")
        $claude = Join-Path $ownCli "claude.exe"
        $env:PATH = "$ownCli;$env:PATH"
    }
    $claudeAccount = Get-Meta "angelo-bench-claude-account"
    if ($claudeAccount) { $env:ANGELO_TEST_CLAUDE_ACCOUNT = $claudeAccount }
    $arguments = @("-I", (Join-Path $tests "check_mcp_hidden_window_windows.py"), "--binary", $exe,
                   "--connections-dir", $Connections, "--task-connection", $claudeProfile.Name, "--claude", $claude,
                   "--claude-config-dir", $claudeProfile.FullName,
                   "--out", (Join-Path $work "proof"))
    if ($Only -eq "billed_show") { $arguments += "--claude-show-only" }
    $said = & $python.FullName @arguments 2>&1 | Out-String
    $code = $LASTEXITCODE
    Set-Content (Join-Path $work "proof.log") $said
    foreach ($line in ($said -split "`n" | Where-Object { $_ -match "^(PASS|FAIL) " })) { Write-Host $line.TrimEnd() }
    Step "hidden_proof" ($code -eq 0 -and (Test-ProofReport (Join-Path $work "proof") $true)) ([ordered]@{ exit = $code; tail = ($said.Trim() -split "`n" | Select-Object -Last 30) -join "`n" })
} catch {
    if ($_.Exception.Message -ne "unbilled: done") { Step "run" $false $_.Exception.Message }
} finally {
    Get-Process -Name Angelo -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue }
    Remove-Angelo "after"
    if ($msiDir) { Remove-Item -Recurse -Force $msiDir -ErrorAction SilentlyContinue }
    if ($ownCli -and (Test-Path $ownCli)) { Remove-Item -Recurse -Force $ownCli -ErrorAction SilentlyContinue }
    if (-not $bucket) { throw "The hidden command has no result bucket" }
    $resultDigest = (Get-FileHash -LiteralPath (Join-Path $work "steps.log") -Algorithm SHA256 -ErrorAction Stop).Hash.ToLowerInvariant()
    & $gcloud storage cp --quiet --recursive $work "gs://$bucket/mcpwin/" 2>&1 | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Could not publish hidden results (gcloud exit $LASTEXITCODE)" }
    Write-Host "results: gs://$bucket/mcpwin/$nonce/"
    Write-Host "results-sha256: $resultDigest"
}
exit $failed
