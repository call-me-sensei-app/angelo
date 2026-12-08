# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
# The bench stage's pre-boot (windows_final_runs.ps1, doc/angelo/final_runs.rst "One boot for a signed-in machine"),
# dot-sourced by it: functions only. They read the stage's own variables ($python313, $finalRuns, $connections,
# $installDir, $bench, $state, $SourceDir) and functions (Invoke-Native, Get-Meta) when called.

# Pre-boot: what must hold before a candidate is worth waiting for. Each check refuses, saying what it found.
function Assert-PrebootReady([string]$StockUrl, [string[]]$Only = @()) {
    if (-not (Test-Path $python313)) { throw "pre-boot refused: no Python 3.13 at $python313 (not a prepared bench machine: run 'bench prep')" }
    # 1. The sign-in: the accounts the marker names, checked again as prep checks them (the files, and each CLI's own
    #    unbilled check when the last preparation's facts name the CLIs: an expired login is no sign-in).
    $marker = Join-Path $connections "SIGNED-IN"
    if (-not (Test-Path $marker)) { throw "pre-boot refused: not signed in (no $marker): run 'bench prep' and sign in over RDP" }
    $line = @(Get-Content $marker | Where-Object { $_ -match "^accounts:" })[0]
    $accounts = @(if ($line) { ($line -replace "^accounts:", "").Split(" ") | Where-Object { $_ -in "claude", "chatgpt" } })
    if ($accounts.Count -eq 0) { $accounts = @("claude", "chatgpt") }
    $check = @($finalRuns, "check-sign-in", "--connections-dir", $connections) + @($accounts | ForEach-Object { @("--account", $_) })
    # The recorded CLIs run only when Angelo's own rule accepts them as recorded (Assert-BenchCliTrusted). Otherwise (a
    # machine whose CLIs an earlier preparation left in the bench's writable folders) the sign-in's files are checked,
    # and the preparation that follows installs the CLIs and checks the sign-in with them before any run.
    try {
        $known = Read-Facts   # A receipt someone else could have changed is not trusted (Read-BenchFacts).
        if ($known -and $known.claude -and $known.codex) {
            Assert-BenchCliTrusted $python313 (Join-Path $SourceDir "scripts\addons_core") $known | Out-Null
            $check += @("--claude", $known.claude, "--codex", $known.codex)
        }
    } catch { Write-Host "== pre-boot: the recorded CLIs are not run ($_); the sign-in's files are checked, the preparation checks it with its CLIs" }
    if ((Invoke-Native $python313 $check) -ne 0) { throw "pre-boot refused: the sign-in ($($accounts -join ', ')) expired or is missing on $env:COMPUTERNAME; check-sign-in above says which: the maintainer signs in again over RDP (bench prep)" }
    # 2. No stale install: a candidate is installed only while it is frozen, then removed (Freeze-MsiCandidate).
    # Bytecode the installed app's Python wrote while it was frozen stays after msiexec /x (it installed none of it):
    # that is no install. Any other file, or a registration, is.
    $left = @(Get-ChildItem $installDir -Recurse -File -Force -ErrorAction SilentlyContinue | Where-Object { $_.Extension -ne ".pyc" })
    $uninstall = @("HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*", "HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*") |
        ForEach-Object { Get-ItemProperty $_ -ErrorAction SilentlyContinue } | Where-Object { $_.DisplayName -like "Angelo*" }
    if ($left.Count -or @($uninstall).Count) {
        throw "pre-boot refused: a stale Angelo install ($installDir holds $($left.Count) files, first $(@($left | Select-Object -First 1 | ForEach-Object { $_.FullName })); registered: $(@($uninstall | ForEach-Object { "$($_.DisplayName) $($_.DisplayVersion)" }) -join ', '))"
    }
    # 3. Stock Blender as the run expects: none when no selected step runs the MCP side; otherwise the URL's build,
    #    and a copy already unpacked from it reports that version.
    $needsArgs = @((Join-Path $SourceDir "tests\python\angelo_agent\final_runs_plan.py"), "needs", "--platform", "windows")
    foreach ($glob in $Only) { $needsArgs += @("--only", $glob) }
    $needs = (& $python313 @needsArgs | Out-String) | ConvertFrom-Json
    if ($LASTEXITCODE -ne 0 -or $null -eq $needs) { throw "pre-boot refused: final_runs_plan.py needs: no step matches '$($Only -join " ")'" }
    $stock = "not needed (no selected step runs the MCP side)"
    if ($needs.mcp_side) {
        if ($StockUrl -notmatch "blender-(\d+\.\d+\.\d+)-windows") { throw "pre-boot refused: the stock URL names no version: $StockUrl" }
        $want = $Matches[1]
        $exe = Join-Path $bench ("stock\" + [IO.Path]::GetFileNameWithoutExtension($StockUrl) + "\blender.exe")
        if (Test-Path $exe) {
            $ErrorActionPreference = "Continue"
            $found = "$(@(& $exe --factory-startup --version 2>$null | Where-Object { $_ -match "^Blender \d" })[0])".Trim()
            $ErrorActionPreference = "Stop"
            if ($found -notmatch "^Blender $([regex]::Escape($want))\b") { throw "pre-boot refused: stock Blender at $exe is '$found', not $want" }
            $stock = $found
        } else { $stock = "$want (unpacked by the preparation)" }
    }
    return [ordered]@{ accounts = $accounts; install = "none"; stock = $stock }
}

# Waits (pre-boot) until the candidate MSI is named in the metadata; the loop's own file keeps the heartbeat's
# progress moving, so the wait is never read as a hung stage. Returns the MSI's metadata value.
function Wait-PrebootCandidate([int]$Minutes, [string]$Nonce, [string]$Commit, [string]$StockUrl, [string[]]$Only) {
    $ready = Assert-PrebootReady $StockUrl $Only
    if ($Nonce -cnotmatch '^[0-9]+-[0-9]+-[0-9a-f]{32}$' -or $Commit -cnotmatch '^[0-9a-f]{40}([0-9a-f]{24})?$') {
        throw "pre-boot needs an exact source nonce and full commit"
    }
    Assert-PrebootIdentity $Nonce $Commit
    $readyFile = Join-Path $state "PREBOOT-READY-$Nonce"
    [IO.File]::WriteAllText($readyFile, "ready-v1|$Nonce|$Commit`n")
    Write-Host "== pre-boot ready: signed in ($($ready.accounts -join ' ')); no Angelo installed; stock: $($ready.stock); $Commit/$Nonce"
    Invoke-Gcloud @("storage", "cp", "--quiet", $readyFile, "gs://$Bucket/result/PREBOOT-READY")
    $waiting = Join-Path $state "preboot-waiting"
    $until = (Get-Date).AddMinutes($Minutes)
    while ((Get-Date) -lt $until) {
        $named = Get-Meta "angelo-bench-candidate-msi" ""
        Assert-PrebootIdentity $Nonce $Commit
        if ($named) { Remove-Item $waiting -ErrorAction SilentlyContinue; return $named }
        Set-Content $waiting "waiting for the candidate MSI until $($until.ToString('o')); $(Get-Date -Format o)"
        Start-Sleep -Seconds 20
    }
    throw "pre-boot: no candidate MSI named within $Minutes minutes (bench deliver)"
}

function Assert-PrebootIdentity([string]$Nonce, [string]$Commit) {
    if ((Get-Meta "angelo-src-nonce" "") -cne $Nonce -or (Get-Meta "angelo-src-commit" "") -cne $Commit) {
        throw "pre-boot source identity changed or does not match the verified tree"
    }
}
