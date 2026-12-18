# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
<#
.SYNOPSIS
  The Windows bench's tools and candidate, installed once and checked every time (dot-sourced by
  windows_final_runs.ps1; doc/angelo/final_runs.rst, "On the Windows machine").

.DESCRIPTION
  Each function installs one thing from its own publisher, checks it, and returns what it is (path, version,
  SHA-256) for facts.json. The two CLIs live in an administrators-only folder, %ProgramFiles%\AngeloBenchCli, staged
  there too (windows_bench_cli.ps1); everything else lives under C:\angelo\bench:
    Install-ClaudeCode   Claude Code from npm (@anthropic-ai/claude-code at the Mac comparator's version), whose
                         package carries the native claude.exe;
    Install-StockCodex   stock OpenAI Codex (unpatched: the MCP side's comparator) from the GitHub release of the
                         agent runtime's pinned version, checked against the SHA-256 GitHub publishes for the asset
                         and OpenAI's Authenticode signature;
    Install-StockBlender stock Blender from download.blender.org (a portable archive; nothing is installed);
    Install-McpRuntime   the pilot's MCP add-on and server (final_runs_mcp.py install);
    Install-OneshotSources the one-shot tests' source pictures the stage downloaded from the private bucket,
                         checked against the tests' SHA-256 pins (final_runs_sources.py check);
    Freeze-MsiCandidate  the candidate MSI installed, its install folder frozen (final_runs.py freeze), uninstalled.
  None of them reads, prints or copies a credential.
#>

# The machine's PATH (moved here from windows_final_runs.ps1, which dot-sources this file before it uses them).
function Refresh-Path {
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [Environment]::GetEnvironmentVariable("Path", "User")
}
function Add-MachinePath([string]$Folder) {
    $machine = [Environment]::GetEnvironmentVariable("Path", "Machine")
    if (($machine.Split(";") | Where-Object { $_ -eq $Folder }).Count -eq 0) {
        [Environment]::SetEnvironmentVariable("Path", "$Folder;$machine", "Machine")
    }
    Refresh-Path
}

. (Join-Path $PSScriptRoot "windows_bench_cli.ps1")   # The CLIs' folder, PATH and trust check (functions only).

function Get-Sha256([string]$Path) { (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant() }

function Get-SignerName([string]$Path) {
    $signature = Get-AuthenticodeSignature -LiteralPath $Path
    if ($signature.Status -ne "Valid" -or -not $signature.SignerCertificate) { return "" }
    return $signature.SignerCertificate.GetNameInfo([System.Security.Cryptography.X509Certificates.X509NameType]::SimpleName, $false)
}

function Get-Download([string]$Url, [string]$OutFile) {
    New-Item -ItemType Directory -Force (Split-Path $OutFile) | Out-Null
    if (-not (Test-Path $OutFile)) {
        $partial = "$OutFile.partial"
        Invoke-WebRequest $Url -OutFile $partial -UseBasicParsing
        Move-Item $partial $OutFile -Force
    }
    return $OutFile
}

function Install-ClaudeCode([string]$Bench, [string]$Version) {
    $ErrorActionPreference = "Continue"   # Native programs' stderr is output here; failures throw below.
    if (-not $Version) { throw "Claude Code: give the Mac comparator's version (claude --version there)" }
    $folder = Join-Path $BenchCliRoot "claude-$Version"
    $claude = Join-Path $folder "claude.exe"
    $protected = Test-BenchCliProtected $folder   # Judged before the repair below: an exposed cache is never reused.
    Protect-BenchCliFolder $folder
    if (-not $protected -or -not (Test-BenchCliInstalled $folder $Version)) {
        if (-not (Test-Path -LiteralPath $BenchNpm)) { throw "npm is not installed at $BenchNpm (Node.js LTS)" }
        # npm installs into an administrators-only stage; only what it put there is run (its version) and copied.
        $stage = New-BenchCliStage "npm-claude-$Version"
        try {
            & $BenchNpm install -g --no-fund --no-audit --prefix $stage "@anthropic-ai/claude-code@$Version" | Out-Host
            if ($LASTEXITCODE -ne 0) { throw "npm could not install @anthropic-ai/claude-code@$Version" }
            # The package's own bin is the native claude.exe of its win32-x64 dependency; one copy outside npm's folder.
            $native = Get-ChildItem -LiteralPath $stage -Recurse -Filter "claude.exe" -ErrorAction SilentlyContinue |
                Where-Object { "$(& $_.FullName --version 2>$null)" -match ("^" + [regex]::Escape($Version) + "\b") } | Select-Object -First 1
            if (-not $native) { throw "npm installed no claude.exe reporting $Version" }
            Get-ChildItem -LiteralPath $folder -Force | Remove-Item -Recurse -Force -ErrorAction Stop
            Copy-Item -LiteralPath $native.FullName $claude -ErrorAction Stop
            [ordered]@{ source = "npm @anthropic-ai/claude-code@$Version"; version = $Version; staged = "administrators-only"
                files = (Get-BenchCliInventory $folder) } | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $folder "PROVENANCE.json") -ErrorAction Stop
        } finally {
            Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
        }
        Protect-BenchCliFolder $folder
    }
    $reported = "$(& $claude --version 2>$null)".Trim()
    if ($reported -notmatch ("^" + [regex]::Escape($Version) + "\b")) { throw "claude.exe reports '$reported', not $Version" }
    return [ordered]@{ path = $claude; version = $reported; sha256 = (Get-Sha256 $claude); source = "npm @anthropic-ai/claude-code@$Version"
        acl = Get-BenchCliAcl $folder }
}

function Install-StockCodex([string]$Bench, [string]$Version) {
    $ErrorActionPreference = "Continue"   # Native programs' stderr is output here; failures throw below.
    if (-not $Version) { throw "stock Codex: give the version (the agent runtime's pin)" }
    $tag = "rust-v$Version"
    $asset = "codex-package-x86_64-pc-windows-msvc.tar.gz"
    $root = Join-Path $BenchCliRoot "codex-stock-$Version"
    $receipt = Join-Path $root "PROVENANCE.json"
    $protected = Test-BenchCliProtected $root   # Judged before the repair below: an exposed cache is never reused.
    Protect-BenchCliFolder $root
    if (-not $protected -or -not (Test-BenchCliInstalled $root $Version)) {
        $release = Invoke-RestMethod "https://api.github.com/repos/openai/codex/releases/tags/$tag" -Headers @{ "User-Agent" = "angelo-bench" }
        $entry = @($release.assets | Where-Object { $_.name -eq $asset })[0]
        if (-not $entry -or $entry.digest -notmatch "^sha256:([0-9a-f]{64})$") { throw "$tag has no $asset with a published SHA-256" }
        $published = $Matches[1]
        # Downloaded, checked and unpacked in an administrators-only stage: the bytes checked are the bytes unpacked.
        $stage = New-BenchCliStage "codex-$Version"
        try {
            $archive = Join-Path $stage $asset
            Invoke-WebRequest $entry.browser_download_url -OutFile $archive -UseBasicParsing -ErrorAction Stop
            $actual = Get-Sha256 $archive
            if ($actual -ne $published) { throw "$asset is $actual, GitHub publishes $published" }
            Get-ChildItem -LiteralPath $root -Force | Remove-Item -Recurse -Force -ErrorAction Stop
            & $BenchTar -xzf $archive -C $root
            if ($LASTEXITCODE -ne 0) { throw "tar could not extract $asset" }
            [ordered]@{ release = $tag; asset = $asset; url = $entry.browser_download_url; sha256 = $actual; version = $Version
                staged = "administrators-only"; files = (Get-BenchCliInventory $root) } | ConvertTo-Json | Set-Content -LiteralPath $receipt -ErrorAction Stop
        } finally {
            Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
        }
        Protect-BenchCliFolder $root
    }
    $codex = Get-ChildItem $root -Recurse -Filter "codex.exe" | Select-Object -First 1
    if (-not $codex) { throw "$root holds no codex.exe" }
    if (-not (Test-Path (Join-Path $codex.DirectoryName "codex-code-mode-host.exe"))) {
        throw "codex-code-mode-host.exe is not beside $($codex.FullName): Codex finds it there"
    }
    $signer = Get-SignerName $codex.FullName
    if ($signer -ne "OpenAI OpCo, LLC") { throw "$($codex.FullName) is not validly signed by OpenAI (signer '$signer')" }
    $reported = "$(& $codex.FullName --version 2>$null)".Trim()
    if ($reported -notmatch ("\s" + [regex]::Escape($Version) + "$")) { throw "stock codex.exe reports '$reported', not $Version" }
    $ripgrep = Get-ChildItem $root -Recurse -Filter "rg.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
    $provenance = Get-Content $receipt -Raw | ConvertFrom-Json
    return [ordered]@{ path = $codex.FullName; version = $reported; sha256 = (Get-Sha256 $codex.FullName); signer = $signer
        package = $provenance.asset; package_sha256 = $provenance.sha256; release = $provenance.release
        files = @(Get-ChildItem $codex.DirectoryName -File | ForEach-Object { $_.Name })
        ripgrep = $(if ($ripgrep) { $ripgrep.FullName } else { "" }); acl = Get-BenchCliAcl $root }
}

function Install-StockBlender([string]$Bench, [string]$Url) {
    $ErrorActionPreference = "Continue"   # Native programs' stderr is output here; failures throw below.
    $name = [IO.Path]::GetFileNameWithoutExtension($Url)
    $zip = Get-Download $Url (Join-Path $Bench ("stock\" + (Split-Path $Url -Leaf)))
    $root = Join-Path $Bench "stock\$name"
    if (-not (Test-Path (Join-Path $root "blender.exe"))) { Expand-Archive $zip -DestinationPath (Split-Path $zip) -Force }
    $exe = Join-Path $root "blender.exe"
    if (-not (Test-Path $exe)) { throw "no blender.exe in $root" }
    $version = @(& $exe --factory-startup --version 2>$null | Where-Object { $_ -match "^Blender \d" })[0]
    return [ordered]@{ path = $exe; version = "$version".Trim(); url = $Url; zip_sha256 = (Get-Sha256 $zip); sha256 = (Get-Sha256 $exe)
        signer = (Get-SignerName $exe) }
}

function Install-McpRuntime([string]$Bench, [string]$Bundle, [string]$Python, [string]$Uv, [string]$SourceDir) {
    $ErrorActionPreference = "Continue"   # Native programs' stderr is output here; failures throw below.
    $digest = (Get-Sha256 $Bundle).Substring(0, 12)
    $mcp = Join-Path $Bench "mcp-$digest"
    # An install that names no interpreter_dir ran on uv's interpreter in the installing account's (SYSTEM's)
    # profile, which the bench user cannot read: the server never started in the bench session. Install it again,
    # self-contained (final_runs_mcp.uv_environment).
    $installed = Join-Path $mcp "INSTALLED.json"
    $selfContained = (Test-Path $installed) -and [bool]((Get-Content $installed -Raw | ConvertFrom-Json).interpreter_dir)
    if (-not $selfContained) {
        Remove-Item $mcp -Recurse -Force -ErrorAction SilentlyContinue
        & $Python (Join-Path $SourceDir "tests\python\angelo_agent\final_runs_mcp.py") install --bundle $Bundle --into $mcp --uv $Uv | Out-Host
        if ($LASTEXITCODE -ne 0) { throw "final_runs_mcp.py install failed" }
    }
    return [ordered]@{ root = $mcp; bundle_sha256 = (Get-Sha256 $Bundle); server_dir = (Join-Path $mcp "mcp_server")
        addon_dir = (Join-Path $mcp "mcp_addon") }
}

function Install-OneshotSources([string]$Folder, [string]$Python, [string]$SourceDir) {
    $ErrorActionPreference = "Continue"   # Native programs' stderr is output here; failures throw below.
    $checked = @(& $Python (Join-Path $SourceDir "tests\python\angelo_agent\final_runs_sources.py") check --dir $Folder 2>&1 |
        ForEach-Object { "$_" })
    if ($LASTEXITCODE -ne 0) { throw "$Folder does not hold the one-shot tests' pinned source pictures: $($checked -join ' ')" }
    $result = ($checked -join "`n") | ConvertFrom-Json
    return [ordered]@{ folder = $Folder; files = $result.files; unexpected = @($result.unexpected) }
}

function Freeze-MsiCandidate([string]$Bench, [string]$Msi, [string]$Sha256, [string]$InstallDir, [string]$SourceDir) {
    $ErrorActionPreference = "Continue"   # Native programs' stderr is output here; failures throw below.
    if ($Sha256 -and $Sha256 -notmatch '^[0-9a-f]{64}$') { throw "The candidate digest must be a full SHA-256" }
    $known = if ($Sha256) { Join-Path $Bench ("candidate-msi-" + $Sha256.ToLowerInvariant().Substring(0, 12)) } else { "" }
    if ($known -and (Test-Path (Join-Path $known "RECEIPT.json"))) {
        $actual = $Sha256.ToLowerInvariant()   # Frozen before: the MSI is not needed again.
    } else {
        $actual = Get-Sha256 $Msi
        if ($Sha256 -and $actual -ne $Sha256.ToLowerInvariant()) { throw "$Msi is $actual, not the candidate $Sha256" }
    }
    $candidate = Join-Path $Bench ("candidate-msi-" + $actual.Substring(0, 12))
    $freeze = Join-Path $SourceDir "tests\python\angelo_agent\final_runs_freeze.py"
    $series = Get-AngeloBlenderSeries $SourceDir
    if (Test-Path (Join-Path $candidate "RECEIPT.json")) {
        & "C:\Python313\python.exe" -I -B $freeze verify-msi $InstallDir $candidate $actual | Out-Host
        if ($LASTEXITCODE -ne 0) { throw "Frozen candidate $candidate did not verify (SHA-256 $actual)" }
    } else {
        if (Test-Path -LiteralPath $candidate) { throw "Incomplete or stale frozen candidate at $candidate" }
        $log = Join-Path $Bench "logs\candidate-install-$($actual.Substring(0, 12)).log"
        New-Item -ItemType Directory -Force (Split-Path $log) | Out-Null
        $work = Join-Path $Bench (".msi-install-" + [guid]::NewGuid().ToString("N"))
        New-Item -ItemType Directory $work -ErrorAction Stop | Out-Null
        try {
            $installer = Join-Path $work (Split-Path $Msi -Leaf)
            Copy-Item -LiteralPath $Msi -Destination $installer -ErrorAction Stop
            if ((Get-Sha256 $installer) -cne $actual) { throw "The MSI changed before installation" }
            # ALLUSERS=1: for every user, in Program Files (the MSI's own default is a per-user install).
            $run = Start-Process msiexec.exe -ArgumentList "/i `"$installer`" ALLUSERS=1 /qn /norestart /l*v `"$log`"" -Wait -PassThru
            if ($run.ExitCode -notin 0, 3010) { throw "msiexec /i $Msi exited with $($run.ExitCode) ($log)" }
            try {
                $python = Join-Path $InstallDir "$series\python\bin\python.exe"
                & $python -I -B $freeze freeze-msi $InstallDir $candidate $actual | Out-Host
                if ($LASTEXITCODE -ne 0) { throw "Freezing the MSI candidate failed" }
            } finally {
                # The frozen copy is the candidate. Uninstall the app and its shell integration.
                $run = Start-Process msiexec.exe -ArgumentList "/x `"$installer`" /qn /norestart" -Wait -PassThru
                if ($run.ExitCode -notin 0, 1605, 3010) { Write-Warning "msiexec /x exited with $($run.ExitCode)" }
            }
        } finally {
            Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
    # The frozen app inherits the bench's access as everything there does: the bench user starts it and its Python. A
    # freeze staged in Python's owner-only temporary folder (2.2.0 drafts' freeze_msi on Windows) kept that access through
    # its rename, and the session could not start the harness (Opus gate dry on angelo-win-ab-opus, 2026-12-01).
    & $BenchIcacls $candidate /reset /T /C /Q | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "could not restore the inherited access of the frozen candidate $candidate" }
    $receipt = Get-Content (Join-Path $candidate "RECEIPT.json") -Raw | ConvertFrom-Json
    return [ordered]@{ folder = $candidate; msi_sha256 = $actual; executable = $receipt.executable
        inventory_sha256 = $receipt.inventory_sha256   # The anchor, read as SYSTEM after verify-msi or a fresh freeze.
        executable_sha256 = $receipt.executable_sha256; version = @($receipt.version)[0..1] -join " | "
        harness_python = (Join-Path $receipt.app "$series\python\bin\python.exe") }
}

# The frozen candidate as the session leaves it (final_runs_freeze.py inventory-record), for the release kit to compare
# with the preparation's anchor (facts.json candidate_source.inventory_sha256). It never fails the session: a record
# that could not be made says why, with ok false.
function Write-BenchCandidateInventory([string]$Python, $Facts, [string]$Record, [string]$Nonce) {
    try {
        $line = (& $Python -I -B (Join-Path $SourceDir "tests\python\angelo_agent\final_runs_freeze.py") inventory-record $Facts.candidate $Nonce) -join ""
        if ($LASTEXITCODE -ne 0 -or -not $line) { throw "final_runs_freeze.py inventory-record exited with $LASTEXITCODE" }
        Set-Content $Record $line
    } catch {
        $why = "$_"   # Even this record failing (a locked file) never keeps the session from writing DONE.
        try { [ordered]@{ schema = 1; nonce = $Nonce; candidate = $Facts.candidate; ok = $false; error = $why } | ConvertTo-Json | Set-Content $Record }
        catch { Write-Host "== the candidate inventory record was not written: $why; $_" }
    }
}

# A gate's pay-per-token key (final_runs_plan.API_KEY_ACCOUNTS, Gemini 4 Carbon's gemini): for each API-key account the
# selected steps bill (final_runs_plan.py needs: api_key_accounts, kept in facts.json), metadata
# angelo-bench-<account>-secret names a Secret Manager secret (angelo-bench-..., a name, never a key), and
# bench_api_key.py saves its key in the bench user's Credential Manager item of the one connection in
# <bench>\<account>-connections ("load": after removing one an earlier request may have left). "unload", at the session's
# end, needs no secret, so it runs for every billed account whatever the metadata says. A selection that bills none
# loads nothing; one that bills an account whose metadata is empty, unreadable or not a bench secret name stops here,
# never echoing the value. The key never passes through here: no argument, variable, file or output holds it; the
# helper's own lines, its refusal reasons included, go to the session log. Returns init's arguments.
function Use-GateKey([string]$Python, [string]$SourceDir, [string]$Bench, [string[]]$Accounts, [string]$Action) {
    $ErrorActionPreference = "Continue"   # This function's scope only: the helper's stderr is its reason.
    $helper = Join-Path $SourceDir "tests\python\angelo_agent\bench_api_key.py"
    $init = @()
    foreach ($account in @($Accounts | Where-Object { $_ })) {
        $folder = Join-Path $Bench "$account-connections"
        $named = @()
        if ($Action -ne "unload") {
            $meta = "angelo-bench-$account-secret"
            $secret = "$(Get-Meta $meta '')".Trim()
            if (-not $secret) { throw "metadata $meta is required: the selected steps bill the $account account (it is unset, or the metadata server did not answer)" }
            if ($secret -cnotmatch '^angelo-bench-[A-Za-z0-9_-]{1,242}$') { throw "metadata $meta is not an angelo-bench-... secret name (its value is not shown: it may be a key)" }
            $named = @("--secret", $secret)
        }
        foreach ($step in $(if ($Action -eq "load") { @("unload", "load") } else { @($Action) })) {
            $lines = @(& $Python $helper $step --account $account --connections-dir $folder @named 2>&1 | ForEach-Object { "$_" })
            $lines | Out-Host
            if ($LASTEXITCODE -ne 0) { throw "bench_api_key.py $step ($account): $(@($lines)[-1])" }
        }
        $init += @("--$account-connections-dir", $folder)
    }
    return $init
}

# The bench user and its profile, credential vault included (removing the account keeps the profile), so nothing of an
# earlier request's user outlives it: a request stopped mid-run skips the stage's own cleanup and leaves that user
# signed in. Its sessions are signed out, then the profile is removed once Windows has unloaded it (logoff returns
# first; up to WaitSeconds). A profile still loaded then loses its credential vaults directly. Returns "" when nothing
# stays, else what stays, for the stage's result.
function Remove-BenchUser([string]$User, [int]$WaitSeconds = 120) {
    $ErrorActionPreference = "Continue"   # quser and logoff write to stderr when there is no session.
    foreach ($line in @(quser 2>$null | Select-Object -Skip 1)) {
        $fields = @("$line".Trim().TrimStart(">") -split "\s+")
        $id = @($fields | Where-Object { $_ -match "^\d+$" })[0]
        if ($fields[0] -eq $User -and $id) { logoff $id 2>$null | Out-Null }
    }
    Remove-LocalUser -Name $User -ErrorAction SilentlyContinue
    $mine = { @(Get-CimInstance Win32_UserProfile | Where-Object { $_.LocalPath -like "C:\Users\$User*" }) }
    $until = (Get-Date).AddSeconds($WaitSeconds)
    while (@(& $mine | Where-Object { $_.Loaded }).Count -and (Get-Date) -lt $until) { Start-Sleep -Seconds 3 }
    & $mine | Where-Object { -not $_.Loaded } | Remove-CimInstance -ErrorAction SilentlyContinue
    $vaults = @(& $mine | ForEach-Object { $userFolder = $_.LocalPath
        foreach ($part in @("AppData\Local\Microsoft\Credentials", "AppData\Roaming\Microsoft\Credentials")) { Join-Path $userFolder $part } })
    $vaults | Where-Object { Test-Path -LiteralPath $_ } | ForEach-Object { Remove-Item -LiteralPath $_ -Recurse -Force -ErrorAction SilentlyContinue }
    $left = @(& $mine)
    if (-not $left) { return "" }
    $kept = @($vaults | Where-Object { Test-Path -LiteralPath $_ })
    "bench user profile still loaded: $(@($left.LocalPath) -join ', ')" + $(if ($kept) { "; credential vault NOT removed: $($kept -join ', ')" } else { " (its credential vault removed)" })
}

# The billed runs' connection store (the stage's $connections): bench\connections, or the store a request names
# (metadata angelo-bench-connections, gcp_windows_bench_inputs.sh): a second sign-in kept beside the first in a
# bench\<name>-connections of its own (angelo-win-ab-opus's claude2-connections, 2026-11-26).
function Get-BenchStoreName {
    $name = "$(Get-Meta 'angelo-bench-connections' '')".Trim(); if (-not $name) { return "connections" }
    if ($name -cnotmatch '^([a-z0-9][a-z0-9-]{0,35}-)?connections$') { throw "metadata angelo-bench-connections '$name': connections or <name>-connections (lowercase letters, digits and -)" }
    return $name
}

# A named store signed in some other way than -SignIn has no marker: the subscriptions it holds are checked (their
# CLIs' unbilled checks, final_runs.py check-sign-in --stored-accounts), and the marker is written naming them when
# they pass, so prep then checks and keeps it as any other. The stage's $finalRuns and Invoke-Native.
function Confirm-NamedStore($Facts, [string]$Name, [string]$Store, [string]$Marker) {
    if ($Name -eq "connections" -or (Test-Path $Marker)) { return }   # bench\connections: signed in by -SignIn only.
    $adopt = @($finalRuns, "check-sign-in", "--connections-dir", $Store, "--claude", $Facts.claude, "--codex", $Facts.codex, "--stored-accounts", "--write-marker")
    if ((Invoke-Native $Facts.harness_python $adopt) -ne 0) { Write-Host "== $Store holds no sign-in that passes check-sign-in (above)" }
}
